#!/usr/bin/env python3
"""Injeta o detector do modelo no Project Jade MMO (Windows, somente ctypes).

Uso:
    python injetar_model.py                 # espera o jogo aparecer e injeta
    python injetar_model.py --list          # lista processos
    python injetar_model.py --pid 1234      # injeta em um PID especifico
    python injetar_model.py --wait 180      # espera ate 180 s pelo jogo
"""

import argparse
import ctypes
from ctypes import wintypes as w
import os
import sys
import time

IS_WIN = sys.platform == "win32"
PROCESS_ALL_ACCESS = 0x001F0FFF
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TH32CS_SNAPPROCESS = 0x00000002
MEM_COMMIT = 0x1000
MEM_RESERVE = 0x2000
MEM_RELEASE = 0x8000
PAGE_READWRITE = 0x04
WAIT_OBJECT_0 = 0x00000000

if not IS_WIN:
    print("ERRO: este injetor so funciona no Windows.", file=sys.stderr)
    raise SystemExit(1)

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", w.DWORD),
        ("cntUsage", w.DWORD),
        ("th32ProcessID", w.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", w.DWORD),
        ("cntThreads", w.DWORD),
        ("th32ParentProcessID", w.DWORD),
        ("pcPriClassBase", w.LONG),
        ("dwFlags", w.DWORD),
        ("szExeFile", w.WCHAR * 260),
    ]


kernel32.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = w.HANDLE
kernel32.Process32FirstW.argtypes = [w.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32FirstW.restype = w.BOOL
kernel32.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32NextW.restype = w.BOOL
kernel32.CloseHandle.argtypes = [w.HANDLE]
kernel32.CloseHandle.restype = w.BOOL
kernel32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
kernel32.OpenProcess.restype = w.HANDLE
kernel32.VirtualAllocEx.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_size_t, w.DWORD, w.DWORD]
kernel32.VirtualAllocEx.restype = ctypes.c_void_p
kernel32.VirtualFreeEx.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_size_t, w.DWORD]
kernel32.VirtualFreeEx.restype = w.BOOL
kernel32.WriteProcessMemory.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
kernel32.WriteProcessMemory.restype = w.BOOL
kernel32.GetModuleHandleW.argtypes = [w.LPCWSTR]
kernel32.GetModuleHandleW.restype = w.HMODULE
kernel32.GetProcAddress.argtypes = [w.HMODULE, ctypes.c_char_p]
kernel32.GetProcAddress.restype = ctypes.c_void_p
kernel32.CreateRemoteThread.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_size_t,
                                        ctypes.c_void_p, ctypes.c_void_p, w.DWORD,
                                        ctypes.POINTER(w.DWORD)]
kernel32.CreateRemoteThread.restype = w.HANDLE
kernel32.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
kernel32.WaitForSingleObject.restype = w.DWORD
kernel32.GetExitCodeThread.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
kernel32.GetExitCodeThread.restype = w.BOOL


def list_processes():
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == w.HANDLE(-1).value or not snap:
        raise ctypes.WinError(ctypes.get_last_error())
    out = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            out.append((entry.th32ProcessID, entry.szExeFile))
            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)
    return out


def find_game(names=("Project Jade MMO.exe", "Project Jade MMO")):
    for pid, name in list_processes():
        low = name.lower()
        if any(n.lower() in low for n in names):
            return pid, name
    return None, None


def inject(pid, dll_path):
    dll_path = os.path.abspath(dll_path)
    if not os.path.isfile(dll_path):
        raise FileNotFoundError(dll_path)

    proc = kernel32.OpenProcess(PROCESS_ALL_ACCESS, False, pid)
    if not proc:
        raise ctypes.WinError(ctypes.get_last_error())

    remote = None
    thread = None
    try:
        buf = ctypes.create_unicode_buffer(dll_path)
        size = ctypes.sizeof(buf)
        remote = kernel32.VirtualAllocEx(proc, None, size, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE)
        if not remote:
            raise ctypes.WinError(ctypes.get_last_error())
        written = ctypes.c_size_t(0)
        if not kernel32.WriteProcessMemory(proc, remote, buf, size, ctypes.byref(written)):
            raise ctypes.WinError(ctypes.get_last_error())

        k32 = kernel32.GetModuleHandleW("kernel32.dll")
        load_lib = kernel32.GetProcAddress(k32, b"LoadLibraryW")
        if not load_lib:
            raise ctypes.WinError(ctypes.get_last_error())

        thread = kernel32.CreateRemoteThread(proc, None, 0, load_lib, remote, 0, None)
        if not thread:
            raise ctypes.WinError(ctypes.get_last_error())
        if kernel32.WaitForSingleObject(thread, 15000) != WAIT_OBJECT_0:
            raise TimeoutError("LoadLibraryW nao retornou em 15 s")

        code = w.DWORD(0)
        kernel32.GetExitCodeThread(thread, ctypes.byref(code))
        if not code.value:
            raise RuntimeError("LoadLibraryW falhou dentro do jogo (DLL errada/32x64?)")
        print(f"OK: {os.path.basename(dll_path)} injetada no PID {pid} (HMODULE=0x{code.value:x})")
        print(f"Log do detector: {os.path.join(os.environ.get('TEMP', '.'), 'jade-model/model.log')}")
    finally:
        if thread:
            kernel32.CloseHandle(thread)
        if remote:
            kernel32.VirtualFreeEx(proc, remote, 0, MEM_RELEASE)
        kernel32.CloseHandle(proc)


def main():
    parser = argparse.ArgumentParser(description="Injeta o detector do modelo no Project Jade")
    parser.add_argument("--pid", type=int, help="PID do jogo")
    parser.add_argument("--dll", default=os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                     "jade_model_probe.dll"))
    parser.add_argument("--wait", type=int, default=120, help="segundos esperando o jogo (0 = nao esperar)")
    parser.add_argument("--list", action="store_true", help="lista processos e sai")
    args = parser.parse_args()

    if args.list:
        for pid, name in list_processes():
            print(f"{pid:8}  {name}")
        return

    pid = args.pid
    if not pid:
        deadline = time.time() + max(0, args.wait)
        while True:
            pid, name = find_game()
            if pid:
                print(f"Jogo encontrado: {name} (PID {pid})")
                break
            if time.time() >= deadline:
                raise SystemExit("Jogo nao encontrado. Inicie o jogo ou use --pid.")
            time.sleep(1)

    inject(pid, args.dll)


if __name__ == "__main__":
    main()
