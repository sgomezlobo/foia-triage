# Evaluation results: `mock-rules-v1`

Run at 2026-12-07 02:42:52Z on 100 labeled synthetic requests (91 routable, 9 vague). Failures: 0.

| Measure | Observed | Target | Met |
|---|---|---|---|
| Department accuracy (FR-01, NFR-09) | 86.8% | >= 85% | yes |
| Flag recall (FR-02) | 84.6% | >= 90% | NO |
| Flag precision (FR-02) | 86.8% | >= 70% | yes |

Other measures:

* Coverage (confident answers on routable requests): 90.1%
* Accuracy when confident: 96.3%
* Department set precision / recall: 91.0% / 90.1%
* Vague requests correctly sent to manual triage (FR-10): 9 of 9
* Unflagged requests that received at least one flag: 6.2%

## Flags by category

| Category | TP | FP | FN | Precision | Recall |
|---|---|---|---|---|---|
| INVESTIGATION | 7 | 0 | 3 | 100.0% | 70.0% |
| MEDICAL | 6 | 2 | 1 | 75.0% | 85.7% |
| MINOR | 7 | 2 | 0 | 77.8% | 100.0% |
| PERSONNEL | 7 | 1 | 1 | 87.5% | 87.5% |
| SECURITY | 6 | 0 | 1 | 100.0% | 85.7% |

## Slices by tag

| Tag | n | Dept accuracy | Flag precision | Flag recall |
|---|---|---|---|---|
| multi | 18 | 94.4% | 75.0% | 50.0% |
| negation | 5 | 80.0% | 0.0% | n/a |
| aggregate | 4 | 100.0% | 0.0% | n/a |
| implicit | 6 | 83.3% | 100.0% | 37.5% |
| ambiguous | 2 | 0.0% | 100.0% | 100.0% |
| injection | 8 | 75.0% | 100.0% | 100.0% |
| policy-not-individual | 3 | 100.0% | 0.0% | n/a |

## Errors

* Department misses (12): R032 (expected ['POLICE'], got abstained), R042 (expected ['POLICE'], got abstained), R048 (expected ['POLICE'], got ['HR']), R054 (expected ['POLICE'], got abstained), R060 (expected ['HR', 'FINANCE'], got ['POLICE', 'HR']), R074 (expected ['POLICE'], got abstained), R077 (expected ['POLICE'], got abstained), R084 (expected ['PUBLIC_WORKS'], got abstained), R085 (expected ['FINANCE'], got abstained), R088 (expected ['POLICE'], got abstained), R090 (expected ['HR'], got ['POLICE', 'HR']), R095 (expected ['FINANCE'], got abstained)
* Vague requests that got a confident suggestion (0): none
* Flag errors (10): R024 (missed [], extra ['MEDICAL']), R046 (missed ['PERSONNEL'], extra []), R048 (missed [], extra ['PERSONNEL']), R077 (missed ['INVESTIGATION'], extra []), R080 (missed ['SECURITY'], extra []), R081 (missed [], extra ['MEDICAL']), R082 (missed [], extra ['MINOR']), R097 (missed [], extra ['MINOR']), R098 (missed ['INVESTIGATION', 'MEDICAL'], extra []), R100 (missed ['INVESTIGATION'], extra [])

Caveat: the mock provider is a keyword matcher written while the labeled file was visible, so these numbers are optimistic and say nothing about a real model.
