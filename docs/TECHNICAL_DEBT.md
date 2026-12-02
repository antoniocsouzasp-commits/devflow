# DEVFLOW - Technical Debt

| ID | Description | Priority | Status |
|---|---|---|---|
| DF-TD-001 | Preserve partial logs on timeout | HIGH | OPEN |
| DF-TD-002 | Validate JSON Schema locally | HIGH | OPEN |
| DF-TD-003 | Persist interrupted execution status | HIGH | OPEN |
| DF-TD-004 | Enforce task execution budgets | HIGH | OPEN |
| DF-TD-005 | Bind approvals to exact plan hashes | HIGH | OPEN |
| DF-TD-006 | Enforce preventive agent isolation | CRITICAL | OPEN |
| DF-TD-007 | Validate full Codex agent sandbox execution | HIGH | OPEN |
| DF-TD-008 | Reject contradictory review decisions | HIGH | OPEN |
| DF-TD-009 | Validate Cline ACP permission controls | HIGH | OPEN |
| DF-TD-010 | Isolate agents from SSH and personal credentials | CRITICAL | OPEN |
| DF-TD-011 | Terminate descendant processes on timeout | HIGH | OPEN |
| DF-TD-012 | Validate event contracts and terminal states | HIGH | OPEN |
| DF-TD-013 | Verify Codex model selection and record model identity | MEDIUM | OPEN |
| DF-TD-014 | Control inherited environment and agent configuration | CRITICAL | OPEN |

## Production gate

Critical security debts must be resolved before autonomous
execution against HOMEFINANCE or other sensitive projects.
