"""Per-lane speed and outcome log, summarised by model.

Two machine-local files under the hooks-state folder, both free of private text:

- ``lane-events.jsonl``: the raw facts a lane produces while it runs, one line each: a gate run
  (``gate_evidence.run``) and a steer sent to the lane (``chief_ops say``). Trimmed by age and size.
- ``lane-log.jsonl``: one row per finished lane, appended by ``active_issue.py remove`` after the
  merge, built from the lane's active-issue marker plus the events and the chief's dispatch mark.

``report.py`` turns the log into the weekly by-model table that ``/learning-log`` carries.
"""
