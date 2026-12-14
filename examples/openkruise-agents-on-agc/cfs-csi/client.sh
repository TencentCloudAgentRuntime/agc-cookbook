# Source from the interactive administrator Bash shell.
k() { kubectl --context "${KUBE_CONTEXT:?}" -n "${NAMESPACE:?}" "$@"; }
