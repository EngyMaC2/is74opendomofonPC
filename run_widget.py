"""PyInstaller entry point.

The package is imported absolutely so that ``from . import config`` inside
``is74_widget`` keeps working in the frozen app (a script has no package
context, so pointing PyInstaller at ``is74_widget/main.py`` directly fails).
"""

from is74_widget.main import main

if __name__ == "__main__":
    raise SystemExit(main())
