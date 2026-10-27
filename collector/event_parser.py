
import re


def parse_trace_line(line):
    pattern = (
        r"(?P<task>.+?)-(?P<pid>\d+)\s+"
        r".*?\s(?P<timestamp>\d+\.\d+):\s+"
        r"(?P<event>block_bio_queue|block_rq_issue|block_rq_complete):\s+"
        r"(?P<details>.*)"
    )

    match = re.search(pattern, line)

    if match is None:
        return None

    event = match.group("event")
    details = match.group("details").strip()

    if event == "block_bio_queue":
        fields = re.search(
            r"(?P<major>\d+),(?P<minor>\d+)\s+"
            r"(?P<rwbs>\S+)\s+"
            r"(?P<sector>\d+)\s+\+\s+"
            r"(?P<nr_sector>\d+)\s+\[(?P<comm>.*?)\]",
            details,
        )
    elif event == "block_rq_issue":
        fields = re.search(
            r"(?P<major>\d+),(?P<minor>\d+)\s+"
            r"(?P<rwbs>\S+)\s+(?P<bytes>\d+)\s+"
            r"\(.*?\)\s+(?P<sector>\d+)\s+\+\s+"
            r"(?P<nr_sector>\d+)",
            details,
        )
    else:
        fields = re.search(
            r"(?P<major>\d+),(?P<minor>\d+)\s+"
            r"(?P<rwbs>\S+)\s+\(.*?\)\s+"
            r"(?P<sector>\d+)\s+\+\s+"
            r"(?P<nr_sector>\d+).*?\[(-?\d+)\]",
            details,
        )

    if fields is None:
        return None

    result = {
        "timestamp": float(match.group("timestamp")),
        "event": event,
        "pid": int(match.group("pid")),
        "process": match.group("task").strip(),
        "device_major": int(fields.group("major")),
        "device_minor": int(fields.group("minor")),
        "rwbs": fields.group("rwbs"),
        "sector": int(fields.group("sector")),
        "nr_sectors": int(fields.group("nr_sector")),
    }

    if event == "block_rq_issue":
        result["bytes"] = int(fields.group("bytes"))
    elif event == "block_rq_complete":
        error_match = re.search(r"\[(-?\d+)\]\s*$", details)
        if error_match is None:
            return None
        result["error"] = int(error_match.group(1))
    else:
        result["bytes"] = int(fields.group("nr_sector")) * 512

    return result
