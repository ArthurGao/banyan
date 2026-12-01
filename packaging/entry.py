"""The packaged client edition's entry point (PyInstaller): a double-click runs `banyan start`."""

from banyan.cli import packaged_main

if __name__ == "__main__":
    packaged_main()
