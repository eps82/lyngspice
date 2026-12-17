# ##################################################################################################
#
#          lyngspice - A simple single-module wrapper for ngspice
#
# Copyright (c) 2017-2026 Ernesto Pérez Serna
# 
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

"""Ngspice is an open-source analog circuit simulator based on Berkeley's prolific spice3f5. Nowadays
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

Building ngspice as a shared library
------------------------------------
ngspice is included in this repository as a git submodule (`ngspice/`), so you can pull upstream
updates and rebuild the shared library locally without relying on external installations:

  git submodule update --init
  # Later, to pull upstream ngspice updates:
  git submodule update --remote ngspice

Linux (64-bit, autotools):
  Install build tools: gcc, make, bison, flex, autoconf, automake, libtool (no X11 or readline
  development headers are needed for the shared library; libsndfile/libsamplerate/libfftw3 dev
  packages are optional). From the repository root:

    cd ngspice
    ./autogen.sh
    mkdir -p releasesh && cd releasesh
    ../configure --with-ngshared --enable-cider --disable-debug CFLAGS="-m64 -O2" LDFLAGS="-m64 -s"
    make -j$(nproc)

  This produces `ngspice/releasesh/src/.libs/libngspice.so`, which lyngspice detects automatically
  without requiring `sudo make install`. (You can still run `sudo make install` or
  `./compile_linux_shared.sh` to install system-wide.)

Windows (64-bit, Visual Studio / MSBuild):
  Install Visual Studio 2022 or newer with the "Desktop development with C++" workload, then run
  the helper script from the repository root:

    powershell -ExecutionPolicy Bypass -File .\build_ngspice_win.ps1

  The script automatically downloads any missing build dependencies (`win_flex_bison`, `libsndfile`,
  `libsamplerate`), detects Visual Studio's MSBuild and C++ platform toolset, compiles
  `ngspice\\visualc\\sharedspice.sln` (`Release|x64` by default; pass `-Configuration ReleaseOMP`
  or `-Rebuild` as needed), and copies `sndfile.dll` and `samplerate.dll` next to the resulting
  `ngspice.dll`.

  Alternatively, on Windows you can build with MSYS2/MinGW-w64 using `ngspice/compile_min_shared.sh`
  or download the prebuilt Windows DLL from the ngspice website.

Library lookup order
--------------------
lyngspice resolves the ngspice shared library in the following order:
  1. Explicit `lib_path` argument passed to `NgSpice(lib_path=...)`
  2. Locally compiled shared library inside the `ngspice/` submodule
  3. `NGSPICE_LIB` environment variable
  4. `ctypes.util.find_library('ngspice')`
  5. Default OS paths in `_LIB_PATHS`

Basic usage:
  
  from lyngspice import NgSpice
  ng = NgSpice()
  data, units = ng.run('circuit.cir') # or alternatively a list of lines with the netlist instead
  
Results are returned as simple dictionaries. See the examples for extra tips.

@author: Ernesto Pérez Serna
"""

import os
import platform
import time
import warnings
from collections import deque
import numpy as np
from ctypes import c_char_p, c_void_p, c_int, c_short, c_double, c_bool, Structure
from ctypes import cast, pointer, POINTER, CFUNCTYPE, py_object, util
from ctypes import cdll as dll
try:
    from _ctypes import FreeLibrary as dlclose
except ImportError:
    try:
        from _ctypes import dlclose
    except ImportError:
        dlclose = None

_REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_LOCAL_LIB_PATHS = {
    'Linux'   :   [os.path.join('ngspice', 'releasesh', 'src', '.libs', 'libngspice.so'),
                   os.path.join('ngspice', 'release', 'src', '.libs', 'libngspice.so'),
                   os.path.join('ngspice', 'debugsh', 'src', '.libs', 'libngspice.so'),
                   os.path.join('ngspice', 'src', '.libs', 'libngspice.so')],
    'Windows' :   [os.path.join('ngspice', 'visualc', 'sharedspice', 'ReleaseOMP.x64', 'ngspice.dll'),
                   os.path.join('ngspice', 'visualc', 'sharedspice', 'Release.x64', 'ngspice.dll'),
                   os.path.join('ngspice', 'visualc', 'sharedspice', 'ReleaseOMP-fftw.x64', 'ngspice.dll'),
                   os.path.join('ngspice', 'visualc', 'sharedspice', 'Debug.x64', 'ngspice.dll'),
                   os.path.join('ngspice', 'release-sh', 'src', '.libs', 'libngspice-0.dll'),
                   os.path.join('ngspice', 'release-sh', 'src', '.libs', 'ngspice.dll')],
    'Darwin'  :   [os.path.join('ngspice', 'releasesh', 'src', '.libs', 'libngspice.dylib'),
                   os.path.join('ngspice', 'release', 'src', '.libs', 'libngspice.dylib'),
                   os.path.join('ngspice', 'src', '.libs', 'libngspice.dylib')],
    'FreeBSD' :   [os.path.join('ngspice', 'releasesh', 'src', '.libs', 'libngspice.so'),
                   os.path.join('ngspice', 'release', 'src', '.libs', 'libngspice.so'),
                   os.path.join('ngspice', 'src', '.libs', 'libngspice.so')]
    }

_LIB_PATHS = {
    'Linux'   :   ['libngspice.so', '/usr/local/lib/libngspice.so'],
    'Windows' :   ['C:\\Program Files\\Spice\\bin_dll\\ngspice.dll',
                   'C:\\Program Files\\Spice64\\bin_dll\\ngspice.dll',
                   'ngspice.dll'],
    'Darwin'  :   ['libngspice.dylib',
                   '/opt/homebrew/lib/libngspice.dylib',
                   '/usr/local/lib/libngspice.dylib'],
    'FreeBSD' :   ['/usr/local/lib/libngspice.so']
    }

_encoding = 'iso8859_15'

_UNITS = [
        '',
        's',
        'Hz',
        'V',
        'A',
        'V/Hz',
        'A/Hz',
        'sqrt(V)/Hz',
        'sqrt(I)/Hz',
        'sqrt(V)',
        'sqrt(I)',
        'Hz',
        'Hz',
        '',
        'C',
        'Ohm',
        'Ohm', 
        'S',
        'W',
        'deg',
        'dB',
        'C',
        'Q'
        ]
_TYPE = [
        'no_type',
        'time',
        'frequency',
        'voltage',
        'current',
        'voltage_density',
        'current_density',
        'sqr_voltage_density',
        'sqr_current_density',
        'sqr_voltage',
        'sqr_current',
        'pole',
        'zero',
        's_parameter',
        'temperature',
        'res',
        'impedance',
        'admittance',
        'power',
        'phase',
        'db',
        'capacitance',
        'charge']
# ########################################### DATA TYPES ###################################################### #

class ngcomplex_t(Structure):
    _fields_ = [('cx_real', c_double), 
                ('cx_imag', c_double)]

class pvector_info(Structure):
    _fields_ = [('v_name', c_char_p), 
                ('v_type', c_int),
                ('v_flags', c_short),
                ('v_realdata', POINTER(c_double)),
                ('v_compdata', POINTER(ngcomplex_t)),
                ('v_length', c_int)
                ]
 
class VecInfo(Structure):
    _fields_ = [('number', c_int),       # number of vector , as postion in the linked list of vectors , starts with 0
                ('vecname', c_char_p),   # name of the actual vector
                ('is_real', c_bool),     # TRUE if the actual vector has real data
                ('pdvec', c_void_p),     # a void pointer to struct dvec *d , the actual vector
                ('pdvecscale', c_void_p) # a void pointer to struct dvec *ds ,the scale vector
                ]

class VecInfoAll(Structure):
    _fields_ = [('name', c_char_p),     
                ('title', c_char_p),  
                ('date', c_char_p),    
                ('type', c_char_p),   
                ('veccount', c_int),    
                ('vecs', POINTER(POINTER(VecInfo))) #the data as an array of vecinfo with length equal to the number of vectors in the plot
                ]
 
class VecValues(Structure):
    _fields_ = [('name', c_char_p),     # name of a specific vector
               ('creal', c_double),     # actual data value
               ('cimag', c_double),     # actual data value
               ('is_scale', c_bool),    # if "name" is the scale vector
               ('is_complex', c_bool)   # if the data are complex numbers
               ]
 
class VecValuesAll(Structure):
    ''' Pointer vecvaluesall to be found as parameter to callback function SendData.'''
    _fields_ = [('veccount', c_int),    # number of vectors in plot
                ('vecindex', c_int),    # index of actual set of vectors, i.e. the number of accepted datapoints
                ('vecsa', POINTER(POINTER(VecValues))) # values of actual set of vectors, indexed from 0 to veccount − 1
                ]

_SendCharType = CFUNCTYPE(c_int, c_char_p, c_int, py_object)
_SendStatType = CFUNCTYPE(c_int, c_char_p, c_int, py_object)
_ControlledExitType = CFUNCTYPE(c_int, c_int, c_bool, c_bool, c_int, py_object)
_SendDataType = CFUNCTYPE(c_int, POINTER(VecValuesAll), c_int, c_int, py_object)
_SendInitDataType = CFUNCTYPE(c_int, POINTER(VecInfoAll), c_int, py_object)
_BGThreadRunningType = CFUNCTYPE(c_int, c_bool, c_int, py_object)
_GetSRCDataType = CFUNCTYPE(c_int, POINTER(c_double), c_double, c_char_p, c_int, py_object)

class Dataset(dict):
    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError as exc:
            raise AttributeError(key) from exc

# ########################################### NGSPICE INTERFACE ############################################### #

class NgSpice:
    _active_instances = 0

    def __init__(self, output=None, lib_path=None):
        self._ng_out = output
        self._external_sources = {}
        self._thread_callback = lambda is_running, lib_id: 0
        self._msg_queue = deque(maxlen=10000)
        self._lib_id = c_int(0)
        self._bg_active = False
        self._shared = None
        self._dll_dir = None

        self.running_os = platform.system()
        self.__lib_loader = dll.LoadLibrary

        self.lib_path = self._resolve_lib_path(lib_path)

        if NgSpice._active_instances > 0:
            warnings.warn(
                "Another NgSpice instance is already active in this process; "
                "ngspice shares global state across instances.",
                RuntimeWarning,
                stacklevel=2,
            )

        self.__attach()

    def _require_attached(self):
        if self._shared is None:
            raise RuntimeError("NgSpice instance is closed")

    def _resolve_lib_path(self, lib_path=None):
        """Resolve the ngspice shared library path: explicit argument, local submodule build, env var, system search, or defaults."""
        if lib_path is not None:
            if not os.path.isfile(lib_path):
                raise FileNotFoundError(f"ngspice shared library not found at '{lib_path}'")
            return lib_path

        local_candidates = [
            os.path.join(_REPO_DIR, rel_path)
            for rel_path in _LOCAL_LIB_PATHS.get(self.running_os, [])
        ]
        for candidate in local_candidates:
            if os.path.isfile(candidate):
                return candidate

        env_path = os.environ.get('NGSPICE_LIB')
        if env_path:
            if not os.path.isfile(env_path):
                raise FileNotFoundError(f"ngspice shared library from NGSPICE_LIB not found at '{env_path}'")
            return env_path

        found = util.find_library('ngspice')
        if found:
            return found

        candidates = _LIB_PATHS.get(self.running_os, [])
        for candidate in candidates:
            if os.path.isfile(candidate):
                return candidate

        raise FileNotFoundError(
            "No ngspice shared library found. Build the ngspice submodule locally, pass lib_path=..., "
            f"set NGSPICE_LIB, add it to PATH/LD_LIBRARY_PATH, or place it in: {candidates}"
        )

    def command(self, command):
        self._require_attached()
        self._msg_queue_flush()
        return self._shared.ngSpice_Command(command.encode(_encoding))

    def is_running(self):
        self._require_attached()
        return bool(self._shared.ngSpice_running())

    def version(self):
        self.command('version -f')
        ngspice, cider, xspice, openmp = [False]*4

        for s in self._drain_messages():
            if 'ngspice-' in s:
                ngspice = s.split('ngspice-', 1)[1].split(':')[0].strip() # stdout ** ngspice-27 : ....
            elif 'CIDER' in s:
                cider = s.split('CIDER', 1)[1].split('(')[0].strip()
            elif 'XSPICE' in s:
                xspice = ('extensions included' in s)
            elif 'OpenMP' in s:
                openmp = ('enabled' in s)

        return {
            'ngspice': ngspice,
            'CIDER'  : cider,
            'XSPICE' : xspice,
            'OpenMP' : openmp
        }

    def _drain_messages(self):
        msgs = []
        while True:
            try:
                msgs.append(self._msg_queue.popleft())
            except IndexError:
                break
        return msgs

    def _msg_queue_flush(self):
        self._msg_queue.clear()


    def load_netlist(self, netlist):
        self._require_attached()

        # Load circuit as a file
        if isinstance(netlist, (str, os.PathLike)):
            return self.command(f"source '{os.fspath(netlist)}'")

        # Load circuit as an array (list) of strings
        else:
            c_netlist = (c_char_p*(len(netlist)+1))()
            for i, line in enumerate(netlist):
                c_netlist[i] = line.rstrip('\r\n').encode(_encoding)
            c_netlist[-1] = None
            return self._shared.ngSpice_Circ(c_netlist)

    def add_external_source(self, name, fun):
        self._external_sources[name.lower()] = fun

    def set_thread_callback(self, fun):
        self._thread_callback = fun

    # Reload ngspice shared library. Use periodically to minimize leaks
    def reset(self):
        self.__detach()
        self.__attach()

    def bg_halt(self):
        return self.command('bg_halt')

    def bg_resume(self):
        self._bg_active = True
        rc = self.command('bg_resume')
        if rc:
            self._bg_active = False
        return rc

    def bg_run(self, netlist=None):
        return self.__run(netlist=netlist, background=True)

    def run(self, netlist=None):
        if self.__run(netlist=netlist, background=False):
            return Dataset(), Dataset()
        else:
            return self.get_data()

    def __run(self, netlist, background):
        command = 'bg_run' if background else 'run'
        if netlist is not None:
            if self.load_netlist(netlist):
                warnings.warn('Error loading netlist. NgSpice.run() aborted', RuntimeWarning, stacklevel=3)
                return 1

        if background:
            self._bg_active = True
        if self.command(command):
            if background:
                self._bg_active = False
            warnings.warn(f"Error simulating netlist. NgSpice.command('{command}') returned 1", RuntimeWarning, stacklevel=3)
            return 1
        return 0


    def get_data(self):
        self._require_attached()
        plots = self._shared.ngSpice_AllPlots()

        data = Dataset()
        units = Dataset()
        if not plots:
            return data, units

        i = 0
        plot_names = []
        while plots[i] is not None:
            plot_names.append(plots[i])
            i += 1

        for plot_name in plot_names:
            all_vectors = self._shared.ngSpice_AllVecs(plot_name)
            s_plot_name = plot_name.decode(_encoding, errors='replace')
            data[s_plot_name] = {}
            units[s_plot_name] = {}
            if not all_vectors:
                continue

            i = 0
            while all_vectors[i] is not None:
                vec_ptr = self._shared.ngGet_Vec_Info(plot_name + b'.' + all_vectors[i])
                # In mixed-mode (analog + XSPICE/event-driven) simulations, ngSpice_AllVecs can
                # list internal or digital/event vectors that ngGet_Vec_Info cannot return as
                # analog vectors (yielding a NULL pointer or empty data buffers).
                if not vec_ptr or not vec_ptr.contents.v_name:
                    i += 1
                    continue

                vec = vec_ptr.contents
                vec_name = vec.v_name.decode(_encoding, errors='replace')

                if vec.v_length < 0:
                    i += 1
                    continue

                if self.is_real(vec.v_flags) and vec.v_realdata:
                    if vec.v_length == 0:
                        z = np.array([], dtype=np.float64)
                    else:
                        z = np.ctypeslib.as_array(vec.v_realdata, (vec.v_length,)).copy()
                elif self.is_complex(vec.v_flags) and vec.v_compdata:
                    if vec.v_length == 0:
                        z = np.array([], dtype=np.float64 if vec_name == 'frequency' else np.complex128)
                    else:
                        x_jy = np.ctypeslib.as_array(cast(vec.v_compdata, POINTER(c_double)), (2*vec.v_length,)).copy()
                        z = np.array(x_jy[0::2], dtype=np.complex128)
                        if vec_name != 'frequency':
                            z.imag = x_jy[1::2]
                        else:
                            z = z.real
                else:
                    # Skip non-analog vectors (e.g., XSPICE event-driven nodes) with no real/complex data
                    i += 1
                    continue

                data[s_plot_name][vec_name] = z
                if 0 <= vec.v_type < len(_UNITS):
                    units[s_plot_name][vec_name] = (_UNITS[vec.v_type], _TYPE[vec.v_type])
                else:
                    units[s_plot_name][vec_name] = ('', 'unknown')
                i += 1

        return data, units

    def __attach(self):
        lib_path = self.lib_path
        if os.path.isfile(lib_path):
            lib_path = os.path.abspath(lib_path)
            if hasattr(os, 'add_dll_directory'):
                self._dll_dir = os.add_dll_directory(os.path.dirname(lib_path))
        self._shared = self.__lib_loader(lib_path)
        NgSpice._active_instances += 1

        self._shared.ngSpice_Init.argtypes = [
            _SendCharType,
            _SendStatType,
            _ControlledExitType,
            _SendDataType,
            _SendInitDataType,
            _BGThreadRunningType,
            py_object,
        ]
        self._shared.ngSpice_Init.restype = c_int

        self._shared.ngSpice_Init_Sync.argtypes = [
            _GetSRCDataType,
            _GetSRCDataType,
            c_void_p,
            POINTER(c_int),
            py_object,
        ]
        self._shared.ngSpice_Init_Sync.restype = c_int

        self._shared.ngSpice_Command.argtypes = [c_char_p]
        self._shared.ngSpice_Command.restype = c_int

        self._shared.ngSpice_Circ.argtypes = [POINTER(c_char_p)]
        self._shared.ngSpice_Circ.restype = c_int

        self._shared.ngSpice_AllPlots.argtypes = []
        self._shared.ngSpice_AllPlots.restype = POINTER(c_char_p)

        self._shared.ngSpice_AllVecs.argtypes = [c_char_p]
        self._shared.ngSpice_AllVecs.restype = POINTER(c_char_p)

        self._shared.ngGet_Vec_Info.argtypes = [c_char_p]
        self._shared.ngGet_Vec_Info.restype = POINTER(pvector_info)

        self._shared.ngSpice_running.argtypes = []
        self._shared.ngSpice_running.restype = c_bool

        self._shared.ngSpice_Init(self._SendChar,
                                  self._SendStat,
                                  self._ControlledExit,
                                  self._SendData,
                                  self._SendInitData,
                                  self._BGThreadRunning,
                                  self)
        self._shared.ngSpice_Init_Sync(self._GetSRCData, self._GetSRCData, None, pointer(self._lib_id), self)

    def _clear_circuits(self):
        ng_out = self._ng_out
        self._ng_out = None
        try:
            self.command('destroy all')
            for _ in range(10000):
                self.command('remcirc')
                msgs = self._drain_messages()
                if any('no circuit loaded' in m for m in msgs):
                    break
        finally:
            self._ng_out = ng_out

    def __detach(self):
        if getattr(self, '_shared', None) is not None:
            try:
                if self._bg_active or self._shared.ngSpice_running():
                    deadline = time.monotonic() + 5.0
                    while (self._bg_active or self._shared.ngSpice_running()) and time.monotonic() < deadline:
                        if self._shared.ngSpice_running():
                            self.command('bg_halt')
                        time.sleep(0.01)
                self._bg_active = False
                self._clear_circuits()
                self.command('quit')
            finally:
                handle = self._shared._handle
                self._shared = None
                NgSpice._active_instances = max(0, NgSpice._active_instances - 1)
                if dlclose is not None:
                    dlclose(handle)
        if getattr(self, '_dll_dir', None) is not None:
            dll_dir = self._dll_dir
            self._dll_dir = None
            dll_dir.close()

    def close(self):
        self.__detach()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    @staticmethod
    def is_real(v_flags):
        return v_flags & 0b1

    @staticmethod
    def is_complex(v_flags):
        return v_flags & 0b10

    def __del__(self):
        self.close()


    # ############################################### Callbacks ##################################################### #

    @staticmethod
    @_ControlledExitType
    def _ControlledExit(exit_status, unloading, exit_upon_quit, lib_id, self):
        return 0

    @staticmethod
    @_BGThreadRunningType
    def _BGThreadRunning(is_running, lib_id, self):
        self._bg_active = not bool(is_running)
        return self._thread_callback(is_running, lib_id)

    # Same function for voltages and currents (just use different identifiers to tell them apart!)
    @staticmethod
    @_GetSRCDataType
    def _GetSRCData(return_value, actual_time, node_name, lib_id, self):
        if not node_name:
            return 1
        node_name = node_name.decode(_encoding, errors='replace').lower()
        if node_name in self._external_sources:
            return_value[0] = self._external_sources[node_name](actual_time)
            return 0
        else:
            warnings.warn(f"Undefined external source '{node_name}'. Returning 0 volts/amperes", RuntimeWarning, stacklevel=2)
            self._external_sources[node_name] = lambda t : 0.0
            return_value[0] = 0.0
            return 1

    @staticmethod
    @_SendCharType
    def _SendChar(p_output, lib_id, self):
        if not p_output:
            return 0
        msg = p_output.decode(_encoding, errors='replace')
        self._msg_queue.append(msg)
        if self._ng_out is not None:
            self._ng_out.write(msg)
            self._ng_out.write('\n')
        return 0

    @staticmethod
    @_SendStatType
    def _SendStat(p_sim_stat, lib_id, self):
        return 0

    @staticmethod
    @_SendDataType
    def _SendData(p_vecvaluesall, nr_of_structs, lib_id, self):
        return 0

    @staticmethod
    @_SendInitDataType
    def _SendInitData(p_vecinfoall, lib_id, self):
        return 0
