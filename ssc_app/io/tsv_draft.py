import csv
import io

FIELDS = ["record_id", "title_245_a", "publication_year_264_c", "barcode_852_p"]

FIELD_LABELS: dict[str, str] = {
    "record_id": "Record ID",
    "title_245_a": "245 $a Title",
    "publication_year_264_c": "264 $c Year (4 digits)",
    "barcode_852_p": "852 $p Barcode (9 digits)",
}


def parse_tsv_rows(raw_bytes: bytes) -> list[dict[str, str]]:
    text = raw_bytes.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text), delimiter="\t")
    return [{k: (row.get(k) or "").strip() for k in FIELDS} for row in reader]


def serialize_tsv_rows(rows: list[dict[str, str]]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=FIELDS, delimiter="\t", lineterminator="\n")
    writer.writeheader()
    for r in rows:
        writer.writerow({k: r.get(k, "") for k in FIELDS})
    return buf.getvalue().encode("utf-8")
