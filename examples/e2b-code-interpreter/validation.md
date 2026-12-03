# Validation record

## Public example, 2026-12-03

The quickstart and Notebook were checked on macOS with Python 3.13.13, `e2b==2.50.0`, and `e2b-code-interpreter==2.9.2`. The real SDK talked to a local HTTP fixture simulating the manager and gateway.

| Check | Result |
| --- | --- |
| Root `make example-setup` | Installed the locked dependencies |
| Root `make example-run` | Sent create, code execution, and delete requests in order and checked the expected output |
| Failure handling | Rejected an invalid endpoint before sending a request. Create failure stopped execution without a retry. Missing traffic token, an interpreter error, and unexpected output all requested cleanup. Delete failure surfaced the sandbox ID. An already absent sandbox counted as cleaned up. |
| Notebook | A real Jupyter kernel received the simulated results `55`, `41`, and `42`, sent both stateful calls with the same context ID, and requested deletion |
| Reference template | Parsed the YAML and checked the Cube runtime and pinned images |
| Customer AGC environment | End-to-end verification pending for this edition |

## Prior AGC pilot, 2026-11-06

A previous edition ran against a test AGC deployment using OpenKruise Agents 0.6.0 controller and manager charts, an adapted 0.6.0 manager, a 0.6.0 gateway, and the 0.3.0 agent-runtime. That pilot tested create, Python execution, contexts, and cleanup with a dedicated HTTPS token issuer and loopback port forwarding.

Before marking this public edition as customer-reproduced, repeat the run with the images, endpoints, tenant key, and template available in the intended customer environment. Observe the sandbox resource disappear after delete and record the deployment versions and result.
