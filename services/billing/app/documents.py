"""Invoice documents: a minimal dependency-free PDF writer and a storage adapter.

Storage: Azure Blob Storage (managed identity) when AZURE_STORAGE_ACCOUNT is set,
otherwise a local folder (INVOICE_DIR) for development.
"""
from __future__ import annotations

import os


def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(lines: list[str]) -> bytes:
    content_lines = ["BT", "/F1 10 Tf", "50 800 Td", "14 TL"]
    for ln in lines:
        content_lines.append(f"({_esc(ln)}) Tj T*")
    content_lines.append("ET")
    stream = "\n".join(content_lines).encode("latin-1", "replace")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, o in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def store_document(name: str, data: bytes) -> str:
    account = os.environ.get("AZURE_STORAGE_ACCOUNT")
    if account:
        from azure.identity import DefaultAzureCredential
        from azure.storage.blob import BlobServiceClient

        svc = BlobServiceClient(f"https://{account}.blob.core.windows.net", credential=DefaultAzureCredential())
        container = os.environ.get("INVOICE_CONTAINER", "invoices")
        svc.get_blob_client(container, name).upload_blob(data, overwrite=True)
        return f"blob://{container}/{name}"
    folder = os.environ.get("INVOICE_DIR", "./invoices")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    with open(path, "wb") as f:
        f.write(data)
    return f"file://{path}"


def load_document(ref: str) -> bytes:
    if ref.startswith("file://"):
        with open(ref[len("file://"):], "rb") as f:
            return f.read()
    container, name = ref[len("blob://"):].split("/", 1)
    from azure.identity import DefaultAzureCredential
    from azure.storage.blob import BlobServiceClient

    svc = BlobServiceClient(f"https://{os.environ['AZURE_STORAGE_ACCOUNT']}.blob.core.windows.net", credential=DefaultAzureCredential())
    return svc.get_blob_client(container, name).download_blob().readall()
