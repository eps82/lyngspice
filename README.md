# lyngspice

Yet another ngspice wrapper for Python, with added features but keeping it simple

## What is lyngspice

Ngspice is an open-source analog circuit simulator based on Berkeley's prolific spice3f5. Nowadays
it also integrates event-driven simulation functionality from XPICE, and is distributed both as a
standalone application and a shared library, providing an interface from third party software.

lyngspice is a minimalistic wrapper to control this shared library from Python, with the goal of
providing easy access to ngspice in native Python code with minimal intrusion, avoiding overcomplicated 
data types or methods.

Many other libraries of this kind exist under different names: PySpice, ngspicepy, ngspyce... My only
reason for writing my own was none of those addressed my needs, either lacking functionality or limiting
it with high level structures. Nonetheless, some ctypes definitions of this version have been taken from 
a now defunct GitHub repository called pyngspice (https://github.com/turboaffe/pyngspice), with some ideas from cffi-based PySpice 
(https://pypi.python.org/pypi/PySpice), whose authors I thank.

This version has been tested on Linux and Windows with ngspice 47:

https://ngspice.sourceforge.io/

## Building ngspice as a shared library

ngspice is included in this repository as a git submodule (`ngspice/`), so you can pull upstream
updates and rebuild the shared library locally without relying on external installations:

```bash
git submodule update --init
# Later, to pull upstream ngspice updates:
git submodule update --remote ngspice
```

### Linux (64-bit, autotools)

Install build tools: gcc, make, bison, flex, autoconf, automake, libtool (no X11 or readline development headers are needed for the shared library; libsndfile/libsamplerate/libfftw3 dev packages are optional). From the repository root:

```bash
cd ngspice
./autogen.sh
mkdir -p releasesh && cd releasesh
../configure --with-ngshared --enable-cider --disable-debug CFLAGS="-m64 -O2" LDFLAGS="-m64 -s"
make -j$(nproc)
```

This produces `ngspice/releasesh/src/.libs/libngspice.so`, which lyngspice detects automatically without requiring `sudo make install`. (You can still run `sudo make install` or `./compile_linux_shared.sh` to install system-wide.)

### Windows (64-bit, Visual Studio / MSBuild)

Install Visual Studio 2022 or newer with the "Desktop development with C++" workload, then run the helper script from the repository root:

```powershell
powershell -ExecutionPolicy Bypass -File .\build_ngspice_win.ps1
```

The script automatically downloads any missing build dependencies (`win_flex_bison`, `libsndfile`, `libsamplerate`), detects Visual Studio's MSBuild and C++ platform toolset, compiles `ngspice\\visualc\\sharedspice.sln` (`Release|x64` by default; pass `-Configuration ReleaseOMP` or `-Rebuild` as needed), and copies `sndfile.dll` and `samplerate.dll` next to the resulting `ngspice.dll`.

Alternatively, on Windows you can build with MSYS2/MinGW-w64 using `ngspice/compile_min_shared.sh` or download the prebuilt Windows DLL from the ngspice website.

### Library lookup order

lyngspice resolves the ngspice shared library in the following order:

1. Explicit `lib_path` argument passed to `NgSpice(lib_path=...)`
2. Locally compiled shared library inside the `ngspice/` submodule
3. `NGSPICE_LIB` environment variable
4. `ctypes.util.find_library('ngspice')`
5. Default OS paths in `_LIB_PATHS`

## Python package installation

`lyngspice` requires Python 3.8+ and `numpy` (defined in `pyproject.toml`). From the repository root, install it in **editable mode** (recommended when using the locally compiled `ngspice/` submodule):

```bash
pip install -e .
```

To also install `matplotlib` for running the scripts in `examples/`:

```bash
pip install -e ".[examples]"
```

An editable install links your Python environment directly to this repository instead of copying the files into `site-packages`, creating a local `lyngspice.egg-info/` directory that stores package metadata for `pip`/`setuptools` (this directory is git-ignored). Keeping the package linked to the repository ensures `lyngspice` automatically finds the shared library compiled inside `ngspice/` and immediately picks up any source or submodule updates.

If you prefer a standard (non-editable) install (`pip install .`), only the `lyngspice` Python module is copied into `site-packages`—in that case, supply the ngspice shared library via `lib_path=...`, the `NGSPICE_LIB` environment variable, or a system-wide installation.

## Basic usage:

```python  
from lyngspice import NgSpice
ng = NgSpice()
data, units = ng.run('circuit.cir') # or alternatively a list of lines with the netlist instead
```
  
Results are returned as simple dictionaries. See the examples for extra tips.