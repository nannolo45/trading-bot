# For AI agents

To try new trading strategies, use the strategy lab: read docs/LAB.md, then
`python lab.py info` (or the MCP server `lab_mcp.py`). Write strategies as rule
recipes, test them on the research period, write journal notes, and crystallize
only through `lab.py crystallize`, with an honest plain-words explanation
(`lab.py explain-template`): it becomes the brief the owner reads. Don't edit files in strategies/, portfolios/,
paper/ or config.yaml directly, and never change the paper trading settings.
The owner wants original ideas, not only proven strategies with new settings: read "Think
outside the box" in docs/LAB.md before your first draft.
Instruments appear as ASSET_1, ASSET_2, ... (blind mode); use those names in recipes and
notes. Renaming an idea doesn't reset its try count: look-alike families count together.
