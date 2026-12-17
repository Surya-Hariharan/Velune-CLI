# Velune repository instructions

## Keep the local code graph current

This rule applies throughout this repository to every coding agent and tool
that creates, edits, renames, or removes project files. After the final
modification, including changes made by generators, formatters, hooks, or
delegated agents, regenerate the local graph from the repository root.

```sh
python scripts/update_code_graph.py
python scripts/update_code_graph.py --check
```

Complete both commands before handing off work that changed files. If another
tool changes the tree afterward, repeat them. Use the repository virtual
environment's Python if `python` points to a different interpreter.

`docs/code-graph.html` is generated local output. Keep it ignored and out of
every commit. Edit `scripts/code_graph_template.html` for layout or reviewed
findings and let the generator update the file inventory and links.
