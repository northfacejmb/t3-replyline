"""`replyline setup | config | uninstall | doctor | hosts`.

Every side effect (commands, file writes, HTTP probes) goes through a Runner so
tests can fake it and `--dry-run` can print the plan instead of doing it.
"""
