from __future__ import annotations

import html
import logging
import socket
import threading
import time
import uuid
import xml.etree.ElementTree as ET

LOG = logging.getLogger("localcast.dlna")
SSDP_GROUP = "239.255.255.250"
SSDP_PORT = 1900
DEVICE_TYPE = "urn:schemas-upnp-org:device:MediaServer:1"
CONTENT_TYPE = "urn:schemas-upnp-org:service:ContentDirectory:1"
CONNECTION_TYPE = "urn:schemas-upnp-org:service:ConnectionManager:1"
DIDL_NS = "urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/"
DC_NS = "http://purl.org/dc/elements/1.1/"
UPNP_NS = "urn:schemas-upnp-org:metadata-1-0/upnp/"
ET.register_namespace("", DIDL_NS)
ET.register_namespace("dc", DC_NS)
ET.register_namespace("upnp", UPNP_NS)


def _xml(value: str) -> str:
    return html.escape(value, quote=True)


class DlnaMediaServer:
    """Small UPnP MediaServer exposing one live desktop/audio item."""

    def __init__(self, host: str, port: int, stream_path: str = "/dlna/live.ts"):
        self.host = host
        self.port = int(port)
        self.stream_path = stream_path
        self.udn = "uuid:" + str(uuid.uuid4())
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._socket: socket.socket | None = None

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def stream_url(self) -> str:
        return self.base_url + self.stream_path

    def device_xml(self) -> str:
        return f"""<?xml version="1.0" encoding="utf-8"?>
<root xmlns="urn:schemas-upnp-org:device-1-0">
 <specVersion><major>1</major><minor>0</minor></specVersion>
 <URLBase>{self.base_url}/</URLBase>
 <device>
  <deviceType>{DEVICE_TYPE}</deviceType>
  <friendlyName>LocalCast Desktop Stream</friendlyName>
  <manufacturer>LocalCast</manufacturer>
  <manufacturerURL>https://github.com/Macilvoy/LocalCast</manufacturerURL>
  <modelDescription>Live Windows desktop and system audio</modelDescription>
  <modelName>LocalCast</modelName>
  <modelNumber>1</modelNumber>
  <presentationURL>{self.base_url}/</presentationURL>
  <UDN>{self.udn}</UDN>
  <serviceList>
   <service><serviceType>{CONTENT_TYPE}</serviceType><serviceId>urn:upnp-org:serviceId:ContentDirectory</serviceId><SCPDURL>/dlna/content-directory.xml</SCPDURL><controlURL>/dlna/control/content-directory</controlURL><eventSubURL>/dlna/event/content-directory</eventSubURL></service>
   <service><serviceType>{CONNECTION_TYPE}</serviceType><serviceId>urn:upnp-org:serviceId:ConnectionManager</serviceId><SCPDURL>/dlna/connection-manager.xml</SCPDURL><controlURL>/dlna/control/connection-manager</controlURL><eventSubURL>/dlna/event/connection-manager</eventSubURL></service>
  </serviceList>
 </device>
</root>"""

    @staticmethod
    def content_directory_scpd() -> str:
        return """<?xml version="1.0" encoding="utf-8"?>
<scpd xmlns="urn:schemas-upnp-org:service-1-0"><specVersion><major>1</major><minor>0</minor></specVersion>
<actionList>
 <action><name>Browse</name><argumentList>
  <argument><name>ObjectID</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_ObjectID</relatedStateVariable></argument>
  <argument><name>BrowseFlag</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_BrowseFlag</relatedStateVariable></argument>
  <argument><name>Filter</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_Filter</relatedStateVariable></argument>
  <argument><name>StartingIndex</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_Index</relatedStateVariable></argument>
  <argument><name>RequestedCount</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_Count</relatedStateVariable></argument>
  <argument><name>SortCriteria</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_SortCriteria</relatedStateVariable></argument>
  <argument><name>Result</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_Result</relatedStateVariable></argument>
  <argument><name>NumberReturned</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_Count</relatedStateVariable></argument>
  <argument><name>TotalMatches</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_Count</relatedStateVariable></argument>
  <argument><name>UpdateID</name><direction>out</direction><relatedStateVariable>SystemUpdateID</relatedStateVariable></argument>
 </argumentList></action>
 <action><name>GetSystemUpdateID</name><argumentList><argument><name>Id</name><direction>out</direction><relatedStateVariable>SystemUpdateID</relatedStateVariable></argument></argumentList></action>
 <action><name>GetSearchCapabilities</name><argumentList><argument><name>SearchCaps</name><direction>out</direction><relatedStateVariable>SearchCapabilities</relatedStateVariable></argument></argumentList></action>
 <action><name>GetSortCapabilities</name><argumentList><argument><name>SortCaps</name><direction>out</direction><relatedStateVariable>SortCapabilities</relatedStateVariable></argument></argumentList></action>
</actionList><serviceStateTable>
 <stateVariable sendEvents="no"><name>A_ARG_TYPE_ObjectID</name><dataType>string</dataType></stateVariable>
 <stateVariable sendEvents="no"><name>A_ARG_TYPE_BrowseFlag</name><dataType>string</dataType></stateVariable>
 <stateVariable sendEvents="no"><name>A_ARG_TYPE_Filter</name><dataType>string</dataType></stateVariable>
 <stateVariable sendEvents="no"><name>A_ARG_TYPE_Index</name><dataType>ui4</dataType></stateVariable>
 <stateVariable sendEvents="no"><name>A_ARG_TYPE_Count</name><dataType>ui4</dataType></stateVariable>
 <stateVariable sendEvents="no"><name>A_ARG_TYPE_SortCriteria</name><dataType>string</dataType></stateVariable>
 <stateVariable sendEvents="no"><name>A_ARG_TYPE_Result</name><dataType>string</dataType></stateVariable>
 <stateVariable sendEvents="yes"><name>SystemUpdateID</name><dataType>ui4</dataType></stateVariable>
 <stateVariable sendEvents="no"><name>SearchCapabilities</name><dataType>string</dataType></stateVariable>
 <stateVariable sendEvents="no"><name>SortCapabilities</name><dataType>string</dataType></stateVariable>
</serviceStateTable></scpd>"""

    @staticmethod
    def connection_manager_scpd() -> str:
        return """<?xml version="1.0" encoding="utf-8"?>
<scpd xmlns="urn:schemas-upnp-org:service-1-0"><specVersion><major>1</major><minor>0</minor></specVersion>
<actionList>
 <action><name>GetProtocolInfo</name><argumentList><argument><name>Source</name><direction>out</direction><relatedStateVariable>SourceProtocolInfo</relatedStateVariable></argument><argument><name>Sink</name><direction>out</direction><relatedStateVariable>SinkProtocolInfo</relatedStateVariable></argument></argumentList></action>
 <action><name>GetCurrentConnectionIDs</name><argumentList><argument><name>ConnectionIDs</name><direction>out</direction><relatedStateVariable>CurrentConnectionIDs</relatedStateVariable></argument></argumentList></action>
 <action><name>GetCurrentConnectionInfo</name><argumentList><argument><name>ConnectionID</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_ConnectionID</relatedStateVariable></argument><argument><name>RcsID</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_RcsID</relatedStateVariable></argument><argument><name>AVTransportID</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_AVTransportID</relatedStateVariable></argument><argument><name>ProtocolInfo</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_ProtocolInfo</relatedStateVariable></argument><argument><name>PeerConnectionManager</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_ConnectionManager</relatedStateVariable></argument><argument><name>PeerConnectionID</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_ConnectionID</relatedStateVariable></argument><argument><name>Direction</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_Direction</relatedStateVariable></argument><argument><name>Status</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_ConnectionStatus</relatedStateVariable></argument></argumentList></action>
</actionList><serviceStateTable>
 <stateVariable sendEvents="yes"><name>SourceProtocolInfo</name><dataType>string</dataType></stateVariable>
 <stateVariable sendEvents="yes"><name>SinkProtocolInfo</name><dataType>string</dataType></stateVariable>
 <stateVariable sendEvents="yes"><name>CurrentConnectionIDs</name><dataType>string</dataType></stateVariable>
 <stateVariable sendEvents="no"><name>A_ARG_TYPE_ConnectionID</name><dataType>i4</dataType></stateVariable>
 <stateVariable sendEvents="no"><name>A_ARG_TYPE_RcsID</name><dataType>i4</dataType></stateVariable>
 <stateVariable sendEvents="no"><name>A_ARG_TYPE_AVTransportID</name><dataType>i4</dataType></stateVariable>
 <stateVariable sendEvents="no"><name>A_ARG_TYPE_ProtocolInfo</name><dataType>string</dataType></stateVariable>
 <stateVariable sendEvents="no"><name>A_ARG_TYPE_ConnectionManager</name><dataType>string</dataType></stateVariable>
 <stateVariable sendEvents="no"><name>A_ARG_TYPE_Direction</name><dataType>string</dataType></stateVariable>
 <stateVariable sendEvents="no"><name>A_ARG_TYPE_ConnectionStatus</name><dataType>string</dataType></stateVariable>
</serviceStateTable></scpd>"""

    def browse_response(self, object_id: str, browse_flag: str, starting_index: int = 0, requested_count: int = 0) -> dict[str, str]:
        if object_id not in ("0", "0/"):
            raise ValueError("No such DLNA object")
        if browse_flag not in ("BrowseDirectChildren", "BrowseMetadata"):
            raise ValueError("Unsupported BrowseFlag")
        if browse_flag == "BrowseMetadata":
            didl = f'<DIDL-Lite xmlns="{DIDL_NS}" xmlns:dc="{DC_NS}" xmlns:upnp="{UPNP_NS}"><container id="0" parentID="-1" restricted="1"><dc:title>LocalCast</dc:title><upnp:class>object.container</upnp:class></container></DIDL-Lite>'
            returned = 1
        else:
            if starting_index == 0:
                didl = f'''<DIDL-Lite xmlns="{DIDL_NS}" xmlns:dc="{DC_NS}" xmlns:upnp="{UPNP_NS}">
<item id="live" parentID="0" restricted="1"><dc:title>Live Desktop + Audio</dc:title><upnp:class>object.item.videoItem</upnp:class><res protocolInfo="http-get:*:video/mpeg:DLNA.ORG_OP=00;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000">{_xml(self.stream_url)}</res></item>
</DIDL-Lite>'''
                returned = 1
            else:
                didl = f'<DIDL-Lite xmlns="{DIDL_NS}" xmlns:dc="{DC_NS}" xmlns:upnp="{UPNP_NS}"></DIDL-Lite>'
                returned = 0
        return {"Result": didl, "NumberReturned": str(returned), "TotalMatches": "1", "UpdateID": "1"}

    def soap_response(self, service: str, action: str, args: dict[str, str]) -> str:
        if service == "content-directory":
            if action == "Browse":
                result = self.browse_response(
                    args.get("ObjectID", "0"),
                    args.get("BrowseFlag", "BrowseDirectChildren"),
                    int(args.get("StartingIndex", "0") or 0),
                    int(args.get("RequestedCount", "0") or 0),
                )
            elif action == "GetSystemUpdateID":
                result = {"Id": "1"}
            elif action == "GetSearchCapabilities":
                result = {"SearchCaps": ""}
            elif action == "GetSortCapabilities":
                result = {"SortCaps": ""}
            else:
                raise ValueError("Unsupported ContentDirectory action")
        elif service == "connection-manager":
            if action == "GetProtocolInfo":
                result = {"Source": "http-get:*:video/mpeg:DLNA.ORG_OP=00;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000", "Sink": ""}
            elif action == "GetCurrentConnectionIDs":
                result = {"ConnectionIDs": "0"}
            elif action == "GetCurrentConnectionInfo":
                result = {"RcsID": "-1", "AVTransportID": "-1", "ProtocolInfo": "http-get:*:video/mpeg:DLNA.ORG_OP=00;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000", "PeerConnectionManager": "", "PeerConnectionID": "-1", "Direction": "Output", "Status": "OK"}
            else:
                raise ValueError("Unsupported ConnectionManager action")
        else:
            raise ValueError("Unknown DLNA service")
        fields = "".join(f"<{key}>{_xml(value)}</{key}>" for key, value in result.items())
        return f'''<?xml version="1.0" encoding="utf-8"?>
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><u:{action}Response xmlns:u="{CONTENT_TYPE if service == 'content-directory' else CONNECTION_TYPE}">{fields}</u:{action}Response></s:Body></s:Envelope>'''

    def parse_soap(self, service: str, body: bytes) -> tuple[str, dict[str, str]]:
        root = ET.fromstring(body)
        action_element = next((node for node in root.iter() if node.tag.endswith("}Body")), None)
        if action_element is None or not list(action_element):
            raise ValueError("Malformed SOAP request")
        action_node = list(action_element)[0]
        action = action_node.tag.split("}")[-1]
        args = {child.tag.split("}")[-1]: child.text or "" for child in list(action_node)}
        return action, args

    def start(self) -> bool:
        if self._thread and self._thread.is_alive():
            return True
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("", SSDP_PORT))
            membership = socket.inet_aton(SSDP_GROUP) + socket.inet_aton("0.0.0.0")
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, membership)
            sock.settimeout(1.0)
        except OSError:
            LOG.exception("Unable to start DLNA SSDP discovery; check firewall and UDP port 1900")
            if sock is not None:
                sock.close()
            return False
        self._socket = sock
        self._stop.clear()
        self._thread = threading.Thread(target=self._serve_ssdp, name="localcast-ssdp", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        if self._socket:
            self._notify("ssdp:byebye")
        self._stop.set()
        if self._socket:
            self._socket.close()
            self._socket = None
        if self._thread:
            self._thread.join(timeout=2)
            self._thread = None

    def _notify(self, nts: str) -> None:
        if self._socket is None:
            return
        targets = [
            ("upnp:rootdevice", self.udn + "::upnp:rootdevice"),
            (self.udn, self.udn),
            (DEVICE_TYPE, self.udn + "::" + DEVICE_TYPE),
            (CONTENT_TYPE, self.udn + "::" + CONTENT_TYPE),
            (CONNECTION_TYPE, self.udn + "::" + CONNECTION_TYPE),
        ]
        for target, usn in targets:
            message = (
                "NOTIFY * HTTP/1.1\r\n"
                f"HOST: {SSDP_GROUP}:{SSDP_PORT}\r\n"
                "CACHE-CONTROL: max-age=120\r\n"
                f"LOCATION: {self.base_url}/dlna/device.xml\r\n"
                f"NT: {target}\r\n"
                f"NTS: {nts}\r\n"
                'SERVER: Windows/10 UPnP/1.1 LocalCast/0.6\r\n'
                f"USN: {usn}\r\n\r\n"
            )
            try:
                self._socket.sendto(message.encode("utf-8"), (SSDP_GROUP, SSDP_PORT))
            except OSError:
                LOG.debug("Unable to send SSDP %s notification", nts, exc_info=True)
                return

    def _serve_ssdp(self) -> None:
        assert self._socket is not None
        last_notify = 0.0
        while not self._stop.is_set():
            if time.monotonic() - last_notify >= 30:
                self._notify("ssdp:alive")
                last_notify = time.monotonic()
            try:
                payload, sender = self._socket.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            message = payload.decode("utf-8", errors="ignore")
            if not message.upper().startswith("M-SEARCH"):
                continue
            headers = {}
            for line in message.split("\r\n")[1:]:
                if ":" in line:
                    key, value = line.split(":", 1)
                    headers[key.strip().casefold()] = value.strip()
            target = headers.get("st", "ssdp:all")
            advertised = {
                "upnp:rootdevice": "upnp:rootdevice",
                self.udn: self.udn,
                DEVICE_TYPE: DEVICE_TYPE,
                CONTENT_TYPE: CONTENT_TYPE,
                CONNECTION_TYPE: CONNECTION_TYPE,
            }
            if target.casefold() != "ssdp:all" and target.casefold() not in {key.casefold() for key in advertised}:
                continue
            matches = list(advertised.values()) if target.casefold() == "ssdp:all" else [advertised[next(k for k in advertised if k.casefold() == target.casefold())]]
            for st in matches:
                response = (
                    "HTTP/1.1 200 OK\r\n"
                    "CACHE-CONTROL: max-age=120\r\n"
                    f"LOCATION: {self.base_url}/dlna/device.xml\r\n"
                    'SERVER: Windows/10 UPnP/1.1 LocalCast/0.6\r\n'
                    f"ST: {st}\r\n"
                    f"USN: {self.udn if st == self.udn else self.udn + '::' + st}\r\n\r\n"
                )
                try:
                    self._socket.sendto(response.encode("utf-8"), sender)
                except OSError:
                    break
