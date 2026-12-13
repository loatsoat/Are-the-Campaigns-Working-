"""Write one hand-verifiable trace per scored case into evaluation/traces/.

trace_case.py prints to stdout and exits at the first halt, which is right for reading
one case and wrong for producing 500 files. This drives its own trace() unchanged,
captures each case's narration, and keeps going so one halt does not hide the rest.
Exits nonzero if any case halted.
"""
import contextlib
import csv
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
for _candidate in (os.path.join(os.path.dirname(os.path.dirname(HERE)), "code"),
                   os.path.dirname(HERE)):
    if os.path.isfile(os.path.join(_candidate, "tools.py")):
        sys.path.insert(0, _candidate)
        break

import tools
import trace_case

csv.field_size_limit(10 ** 7)
OUT = os.path.join(HERE, "traces")


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(tools.ROOT, "dataset", "marketing_requests.csv")
    with open(path, newline="", encoding="utf-8") as fh:
        requests = list(csv.DictReader(fh))
    con = tools.connect()
    tools.build_brief_index(con)

    failures = []
    for request in requests:
        cid = request["case_id"]
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                trace_case.trace(con, request)
        except Exception as exc:  # a halt, or anything else the narration hits
            failures.append((cid, "%s: %s" % (type(exc).__name__, exc)))
            continue
        with io.open(os.path.join(OUT, cid + ".txt"), "w", encoding="utf-8",
                     newline="\n") as fh:
            fh.write(buf.getvalue())

    print("traced %d of %d case(s) into evaluation/traces/"
          % (len(requests) - len(failures), len(requests)))
    for cid, err in failures:
        print("  HALT %s %s" % (cid, err))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
