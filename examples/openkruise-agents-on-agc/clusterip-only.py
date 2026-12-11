#!/usr/bin/env python3
"""Remove the manager chart's public host-based Ingress from the Helm output."""
import re
import sys

manifest = sys.stdin.read()
documents = re.split(r"(?m)^---[ \t]*\r?\n", manifest)
for document in documents:
    if document.strip() and not re.search(r"(?m)^kind:[ \t]*Ingress[ \t]*(?:#.*)?$", document):
        sys.stdout.write("---\n" + document)
        if not document.endswith("\n"):
            sys.stdout.write("\n")
