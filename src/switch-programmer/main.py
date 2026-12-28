"""Start Switch Programmer."""
import pathlib
import runpy

runpy.run_path(str(pathlib.Path(__file__).resolve().parent / "server" / "app.py"), run_name="__main__")
