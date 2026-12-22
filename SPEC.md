# Specification

This file says what the system does. It is written as clauses. A clause says one thing the system does, in a way a case can prove.

A clause is a heading that starts with its ID: `C`, then a number. The manifest names the clause that each case proves. A clause is satisfied when every one of its cases passes.

Only a shape pull request changes this file, the cases, and the manifest.

## Clauses

### C1: The version

`hello --version` prints `hello`, a space, and the version, then a newline. It exits with code 0.

### C4: Literal text

For a valid level 1 template, `expand TEMPLATE [NAME=VALUE ...]` keeps literal text in order, including text before, between and after expressions. It copies reserved and unreserved URI characters and existing percent-encoded triplets unchanged. It encodes each other literal character as UTF-8 and writes each byte as `%` followed by two uppercase hexadecimal digits. The command prints the expanded URI followed by a newline and exits with code 0, even when the template contains no expressions.
