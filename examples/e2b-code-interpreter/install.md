# Prepare the E2B example on AGC

This guide is for the cluster administrator. Start with an AGC cluster that has Cube and an OpenKruise Agents deployment configured for your environment. Use the [AGC product documentation](https://cloud.tencent.com/document/product/1814/138365) and [upstream OpenKruise Agents documentation](https://github.com/openkruise/agents) to prepare the base services. Upstream installation and the AGC integration have separate configuration requirements.

## 1. Check the cluster

Confirm that the current kubectl context points to the intended AGC cluster. The commands below assume that OpenKruise Agents is installed in `sandbox-system`. Use the namespace and service names from your deployment.

```sh
kubectl config current-context
kubectl get runtimeclass cube
kubectl get nodes -l agc.cloud.tencent.com/cube-ready=true
kubectl get crd sandboxsets.agents.kruise.io
kubectl -n sandbox-system get deploy,svc
```

The manager must provide the E2B create, connect, and delete APIs. Configure the gateway to validate a sandbox-scoped traffic token returned by the manager. The historical pilot used an adapted OpenKruise Agents manager and an HTTPS token issuer. Use the manager image, issuer, and gateway configuration validated for your deployment. See [the pilot versions](validation.md).

## 2. Prepare a Code Interpreter template

Reuse an existing Cube Code Interpreter template when possible. For an isolated pilot, review the [reference SandboxSet](install/code-interpreter.yaml). It specifies the Cube runtime, a Cube-ready node selector, the Code Interpreter and agent-runtime image digests, and JWT authentication. It starts the interpreter as root inside the sandbox. Review the workload settings and verify image pull access on your target nodes.

If the name or namespace is already in use, compare the existing template first. If you choose another namespace, align it with the scope of the tenant key.

```sh
kubectl apply --dry-run=server -f install/code-interpreter.yaml
kubectl apply -f install/code-interpreter.yaml
kubectl -n sandbox-system get sandboxset cube-code
```

The reference template sets replicas to zero. Expect the first API request to create a sandbox on demand. Prepare the runtime images on the target nodes before handing off the template.

## 3. Check and hand off access

- Verify the manager API and data gateway are reachable from the developer environment. Use HTTPS with certificates the client trusts. For a pilot with local port forwarding, bind only to the loopback address and give the developer the corresponding local URLs.
- Verify the gateway rejects requests without a valid sandbox token and confirm the tenant can create and delete a sandbox using this template.
- Share the two base URLs, a tenant-scoped API key, and the template ID. Keep the key's delivery separate from the example files and use the team's credential delivery channel.
- Run the [example](README.md) once with the same tenant access. Record the cluster configuration, deployment versions, execution result, and observed removal of the sandbox before inviting participants.
