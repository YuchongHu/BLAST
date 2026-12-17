import os


def build_pre_hook(cmdobj):
    # -DCMAKE_POLICY_VERSION_MINIMUM=3.5 suppresses the cmake_minimum_required
    # compatibility error introduced in CMake >= 3.5 for projects declaring
    # VERSION < 3.5 (libcrush's CMakeLists.txt still uses VERSION 2.4.0).
    os.system(""" set -ex
    rm -fr build/tmp
    mkdir -p build/tmp
    ( cd build/tmp ; cmake -DCMAKE_POLICY_VERSION_MINIMUM=3.5 ../../crush/libcrush )
    cp build/tmp/acconfig.h crush/libcrush
    rm -fr build/tmp
    """)


def build_post_hook(cmdobj):
    os.unlink("crush/libcrush/acconfig.h")
