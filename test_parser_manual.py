
from collector.event_parser import parse_trace_line

line = "worker-123 [001] .... 123.456: block_rq_issue: 8,0 RA 4096 () 100 + 8 none,0,0 [worker]"

result = parse_trace_line(line)

print(result)
