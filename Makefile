.PHONY: install seed run test evaluate latency
install:   ; pip install -r requirements-dev.txt
seed:      ; python -m foia_triage.seed --demo-cases
run:       ; python -m foia_triage
test:      ; python -m pytest
evaluate:  ; python scripts/evaluate.py
latency:   ; python scripts/latency.py 60
