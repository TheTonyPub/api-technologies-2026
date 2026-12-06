"""Synthetic SPARK SOAP and ABS REST inputs for the private Compose project."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

NS = "urn:apiuniv:verify"
SOAP = "http://schemas.xmlsoap.org/soap/envelope/"
INNS = ("9960000001", "9960000002")
DATES = ("2026-01-02", "2026-01-03", "2026-01-01", "2026-01-04", "2026-01-05")
ADDRESSES = ("Initial address", "Changed address", "Stale address", "Redis recovery", "Kafka recovery")
LOCK = threading.Lock()
revision = 0


def fields(*names):
    return "".join(f'<xsd:element name="{name}" type="xsd:string" minOccurs="0"/>' for name in names)


def schema(name, contents):
    return f'<xsd:element name="{name}"><xsd:complexType><xsd:sequence>{contents}</xsd:sequence></xsd:complexType></xsd:element>'


def wsdl():
    companies = ('<xsd:element name="Companies"><xsd:complexType><xsd:sequence>'
                 '<xsd:element name="Company" type="xsd:string" minOccurs="0" maxOccurs="unbounded"/>'
                 '</xsd:sequence></xsd:complexType></xsd:element>')
    page = fields("Total", "Page") + companies
    operations = {
        "Authenticate": (fields("Login", "Password"), fields("SessionId")),
        "GetCompanyList": (fields("Page", "PageSize"), page),
        "GetChangedCompanies": (fields("Since", "Page", "PageSize"), page),
        "GetCompanyShortReport": (fields("INN"), fields("INN", "OGRN", "ShortName", "RegistrationDate",
                                                        "Status", "LegalAddress", "GroupId", "GroupRelation",
                                                        "ActualDate", "OkvedCode", "OkvedName")),
        "GetCompanyGroup": (fields("INN"), fields("GroupId", "GroupName")),
    }
    schemas, messages, ports, bindings = [], [], [], []
    for name, (request, response) in operations.items():
        schemas.extend((schema(name, request), schema(name + "Response", response)))
        messages.extend(f'<message name="{part}"><part name="parameters" element="tns:{part}"/></message>'
                        for part in (name, name + "Response"))
        ports.append(f'<operation name="{name}"><input message="tns:{name}"/>'
                     f'<output message="tns:{name}Response"/></operation>')
        bindings.append(f'<operation name="{name}"><soap:operation soapAction="{NS}/{name}"/>'
                        '<input><soap:body use="literal"/></input><output><soap:body use="literal"/></output>'
                        '</operation>')
    return f"""<definitions xmlns="http://schemas.xmlsoap.org/wsdl/" xmlns:tns="{NS}"
      xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:soap="http://schemas.xmlsoap.org/wsdl/soap/"
      targetNamespace="{NS}">
      <types><xsd:schema targetNamespace="{NS}" elementFormDefault="qualified">{"".join(schemas)}</xsd:schema></types>
      {"".join(messages)}
      <portType name="Port">{"".join(ports)}</portType>
      <binding name="Binding" type="tns:Port"><soap:binding style="document"
        transport="http://schemas.xmlsoap.org/soap/http"/>{"".join(bindings)}</binding>
      <service name="Spark"><port name="Spark" binding="tns:Binding"><soap:address
        location="http://fixture:8000/spark"/></port></service>
    </definitions>"""


def element(name, value):
    return f"<{name}>{escape(str(value))}</{name}>"


class Handler(BaseHTTPRequestHandler):
    def send(self, value, content_type="application/json", status=200):
        data = (json.dumps(value) if content_type == "application/json" else value).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlsplit(self.path)
        if path.path == "/spark" and path.query == "wsdl":
            self.send(wsdl(), "text/xml")
        elif path.path == "/health":
            self.send({"status": "ok"})
        else:
            self.send({}, status=404)

    def do_POST(self):
        global revision
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/revision":
            value = json.loads(raw)["revision"]
            if type(value) is not int or not 0 <= value < len(DATES):
                self.send({}, status=400)
                return
            with LOCK:
                revision = value
            self.send({"revision": value})
            return
        if self.path == "/abs/v1/legal-clients:lookup":
            inns = json.loads(raw)["inns"]
            self.send({"items": [{"inn": inn, "is_bank_client": inn == INNS[1]} for inn in inns]})
            return
        if self.path != "/spark":
            self.send({}, status=404)
            return
        operation = ET.fromstring(raw).find(f"{{{SOAP}}}Body")[0]
        name = operation.tag.split("}")[-1]
        with LOCK:
            updated = revision
        if name == "Authenticate":
            value = element("SessionId", "fixture-session")
        elif name in ("GetCompanyList", "GetChangedCompanies"):
            selected = INNS if name == "GetCompanyList" else (INNS[:1] if updated else ())
            page = int(operation.findtext(f"{{{NS}}}Page", "1"))
            value = element("Total", len(selected)) + element("Page", page)
            value += f'<Companies>{"".join(element("Company", inn) for inn in selected[page - 1:page])}</Companies>'
        elif name == "GetCompanyShortReport":
            inn = operation.findtext(f"{{{NS}}}INN")
            index = INNS.index(inn)
            current = updated if index == 0 else 0
            values = {
                "INN": inn, "OGRN": f"102{inn}", "ShortName": f"Fixture {index + 1}",
                "RegistrationDate": "2012-03-15", "Status": "ACTIVE", "LegalAddress": ADDRESSES[current],
                "GroupId": "fixture-group", "GroupRelation": "PARENT" if index == 0 else "SUBSIDIARY",
                "ActualDate": DATES[current] + "T00:00:00Z",
            }
            if index == 0:
                values.update(OkvedCode="64.19", OkvedName="Fixture activity")
            value = "".join(element(field, data) for field, data in values.items())
        elif name == "GetCompanyGroup":
            value = element("GroupId", "fixture-group") + element("GroupName", "Fixture group")
        else:
            self.send({}, status=400)
            return
        self.send(f'<s:Envelope xmlns:s="{SOAP}"><s:Body><{name}Response xmlns="{NS}">'
                  f'{value}</{name}Response></s:Body></s:Envelope>', "text/xml")


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
