# Specification

This file says what the system does. It is written as clauses. A clause says one thing the system does, in a way a case can prove.

A clause is a heading that starts with its ID: `C`, then a number. The manifest names the clause that each case proves. A clause is satisfied when every one of its cases passes.

Only a shape pull request changes this file, the cases, and the manifest.

## Clauses

### C1: The version

`hello --version` prints `hello`, a space, and the version, then a newline. It exits with code 0.
