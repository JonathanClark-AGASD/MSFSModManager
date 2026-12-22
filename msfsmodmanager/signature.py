"""Digital signature (Authenticode) check for a Windows installer. No GTK.

Uses `osslsigncode verify`, which checks the signature, that the file still matches the hash the
signature covers, and the certificate chain up to a root in the system's certificate list.
That list is the public CAs Linux trusts for the web, not Windows' own list, so a file signed
by a Microsoft-only root shows as "can't be checked", never as verified.

A signer's name is only ever reported as verified for status "valid".
"""
import os
import re
import shutil
import subprocess
from dataclasses import dataclass

TIMEOUT = 40
CA_FILES = ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/cert.pem")


@dataclass
class Result:
    status: str      # valid, altered, untrusted, unsigned, unchecked
    signer: str = ""
    detail: str = ""

    def text(self):
        s = self.signer
        return {
            "valid": f"Digital signature: valid. Signed by {s}. The file hasn't been changed since, and the "
                     "certificate chains to a trusted authority. That tells you who made it, not that it is harmless.",
            "untrusted": (f"Digital signature: the file matches its signature, but the certificate isn't trusted "
                          f"here, so the name isn't verified (it claims to be from {s})." if s else
                          "Digital signature: present, but its certificate isn't trusted here."),
            "altered": "Digital signature: the file was changed after it was signed. Don't run it.",
            "unsigned": "Digital signature: not signed. That is common for small or older programs, "
                        "but it means there's no way to tell who made it.",
            "unchecked": "Digital signature: couldn't be checked" + (f" ({self.detail})." if self.detail else "."),
        }[self.status]


def ca_file():
    return next((p for p in CA_FILES if os.path.isfile(p)), "")


def tool():
    return shutil.which("osslsigncode") or ""


def _signer(out):
    """Common name (else organisation) from the first subject line after "Signer's certificate"."""
    i = out.find("Signer's certificate")
    m = re.search(r"Subject:\s*(.+)", out[i:] if i >= 0 else out)
    if not m:
        return ""
    subj = m.group(1).strip()
    for key in ("CN", "O"):
        mm = re.search(rf"(?:^|[,/]\s*){key}\s*=\s*([^,/]+)", subj)
        if mm and mm.group(1).strip():
            return mm.group(1).strip()
    return ""


def parse(rc, out, err=""):
    text = out + "\n" + err
    if "Signature verification: ok" in out and rc == 0:
        signer = _signer(out)
        if signer:
            return Result("valid", signer)
        return Result("unchecked", detail="the signer's name couldn't be read")
    if "Signature verification: failed" in out:
        return Result("untrusted", _signer(out))
    if "Unable to extract existing signature" in text or "No signature found" in text:
        return Result("unsigned")
    if "Number of verified signatures" in out and "Message digest algorithm" not in out:
        return Result("altered")
    return Result("unchecked", detail="unexpected answer from the checker")


def check(path, run=None):
    """Check one .exe/.msi. Never raises; blocks up to TIMEOUT seconds, so call it from a worker
    thread. `run(argv)` -> (rc, stdout, stderr) is replaceable for tests."""
    exe, ca = tool(), ca_file()
    if run is None:
        if not exe:
            return Result("unchecked", detail="the signature checker isn't installed")
        if not ca:
            return Result("unchecked", detail="no certificate list was found")

        def run(argv):
            r = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=TIMEOUT)
            return r.returncode, r.stdout, r.stderr
    try:
        rc, out, err = run([exe or "osslsigncode", "verify", "-CAfile", ca, "-in", path])
    except subprocess.TimeoutExpired:
        return Result("unchecked", detail="it took too long")
    except OSError as e:
        return Result("unchecked", detail=e.strerror or "couldn't start the checker")
    return parse(rc, out, err)
