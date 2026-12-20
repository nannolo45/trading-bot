"""Add docker/watchdog.js to Streamlit's index.html (run once while the Docker image is built)."""
import pathlib
import sys

import streamlit

index = pathlib.Path(streamlit.__file__).parent / "static" / "index.html"
script = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
html = index.read_text(encoding="utf-8")
if "tb-watchdog" not in html:
    if "</head>" not in html:
        sys.exit("add_watchdog: no </head> in Streamlit's index.html")
    html = html.replace("</head>", f"<script>{script}</script></head>", 1)
    index.write_text(html, encoding="utf-8")
print("watchdog added to", index)
