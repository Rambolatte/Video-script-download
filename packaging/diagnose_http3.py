"""Vorübergehend: woran scheitert die Zertifikatsprüfung über HTTP/3 unter Windows?"""
import hashlib, os, socket, ssl, sys

import certifi
from curl_cffi import Curl, CurlOpt, requests
import curl_cffi.curl as cc

print("curl:", Curl().version(), "| certifi:", certifi.__version__, certifi.where())
print("curl_cffi-Vorgabe:", cc.DEFAULT_CACERT, "|", ssl.get_default_verify_paths())
print({k: v for k, v in os.environ.items() if "SSL" in k or "CERT" in k or "CA_BUNDLE" in k})
for host in ("www.youtube.com", "www.google.com", "cloudflare-quic.com"):
    for label, ctx in (("certifi", ssl.create_default_context(cafile=certifi.where())),
                       ("unsicher, nur zum Ansehen", ssl._create_unverified_context())):
        try:
            with socket.create_connection((host, 443), 10) as raw, \
                    ctx.wrap_socket(raw, server_hostname=host) as tls:
                print(f"\nPython-TLS {host} [{label}]: OK")
                for der in tls.get_unverified_chain():
                    pem = ssl.DER_cert_to_PEM_cert(der)
                    from cryptography import x509
                    c = x509.load_der_x509_certificate(der)
                    print("   ", c.subject.rfc4514_string(), "<-", c.issuer.rfc4514_string())
        except Exception as error:
            print(f"\nPython-TLS {host} [{label}]: {error}")
        if label == "certifi":
            continue
    url = f"https://{host}/generate_204" if "goo" in host or "you" in host else f"https://{host}/"
    for version in ("v2", "v3only"):
        for imp in (None, "chrome"):
            for name, verify in (("certifi", certifi.where()), ("Vorgabe", True)):
                try:
                    r = requests.get(url, http_version=version, impersonate=imp, verify=verify, timeout=10)
                    res = f"{r.status_code} http{r.http_version}"
                except Exception as error:
                    res = f"{type(error).__name__}: {str(error)[:140]}"
                print(f"  {version:7} impersonate={imp!s:7} verify={name:8} -> {res}")
sys.stdout.flush()
