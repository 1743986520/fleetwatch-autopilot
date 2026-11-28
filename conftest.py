import os
import sys

# Make the repo root importable (fleetwatch package + mockserver package)
# no matter where pytest is invoked from.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
