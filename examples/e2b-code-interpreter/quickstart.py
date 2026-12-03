from contextlib import contextmanager
import os
import sys
from urllib.parse import urlsplit
from uuid import uuid4

from e2b_code_interpreter import Sandbox


class CookbookError(RuntimeError):
    pass


def required_setting(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise CookbookError(f"Set {name} in .env or in your environment.")
    return value


def endpoint(name):
    value = required_setting(name)
    try:
        url = urlsplit(value)
        url.port  # Validate a port when supplied.
        allowed_scheme = url.scheme == "https" or (
            url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}
        )
        if (
            allowed_scheme
            and url.hostname
            and url.username is None
            and not (url.query or url.fragment or any(char.isspace() for char in value))
        ):
            return value.rstrip("/")
    except ValueError:
        pass
    raise CookbookError(f"{name} must be an HTTPS base URL or a loopback HTTP URL.")


@contextmanager
def open_sandbox():
    api_url = endpoint("E2B_API_URL")
    sandbox_url = endpoint("E2B_SANDBOX_URL")
    api_key = required_setting("E2B_API_KEY")
    template = required_setting("AGC_E2B_TEMPLATE")
    run_id = uuid4().hex
    print(f"Run ID = {run_id}", flush=True)

    try:
        sandbox = Sandbox.create(
            template=template,
            api_url=api_url,
            sandbox_url=sandbox_url,
            api_key=api_key,
            debug=False,
            retries=0,
            timeout=300,
            request_timeout=60,
            metadata={
                "e2b.agents.kruise.io/create-on-no-stock": "true",
                "agc-cookbook-run-id": run_id,
            },
        )
    except Exception as error:
        raise CookbookError(
            f"Create failed ({type(error).__name__}). Check run {run_id} before retrying."
        ) from None

    try:
        print(f"Sandbox ID = {sandbox.sandbox_id}", flush=True)
        if not sandbox.traffic_access_token:
            raise CookbookError("Manager did not return a sandbox traffic token.")
        yield sandbox
    finally:
        try:
            deleted = sandbox.kill(request_timeout=30)
        except Exception as error:
            raise CookbookError(
                f"Delete failed ({type(error).__name__}). "
                f"Ask the administrator to check sandbox {sandbox.sandbox_id}."
            ) from None
        status = "delete accepted" if deleted else "already absent"
        print(f"Cleanup = {status}", flush=True)


def check_result(sandbox, code, expected, **kwargs):
    try:
        result = sandbox.run_code(code, timeout=30, request_timeout=45, **kwargs)
    except Exception as error:
        raise CookbookError(f"Python request failed ({type(error).__name__}).") from None

    if result.error:
        raise CookbookError("Python execution returned an error. Check sandbox logs.")
    if "".join(result.logs.stdout).strip() != expected:
        raise CookbookError(f"Unexpected Python result. Expected {expected}.")
    print(f"Python result = {expected}", flush=True)


def main():
    try:
        with open_sandbox() as sandbox:
            check_result(sandbox, "print(sum([12, 18, 25]))", "55")
    except CookbookError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
