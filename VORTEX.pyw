"""
VORTEX Trading Bot — Двойной клик для запуска.
Открывает GUI без консольного окна (Windows).
"""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gui import VortexApp
VortexApp().run()
