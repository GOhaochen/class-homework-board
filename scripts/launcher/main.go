// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 BD1BWG
//
//go:build windows

// 班级作业板 launcher: starts the bundled pythonw.exe with app.pyc (compiled
// classroom build) or app.py (source checkout), forwarding any arguments.  It
// deliberately exits immediately so the Python app owns the lifetime of the
// window and the LAN server.
package main

import (
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
	"unsafe"
)

var (
	user32      = syscall.NewLazyDLL("user32.dll")
	messageBoxW = user32.NewProc("MessageBoxW")
	// AllowSetForegroundWindow lets this (user-started) launcher pass foreground
	// permission to the pythonw child, so a second instance can raise the
	// already-running window on real Windows.
	allowSetForegroundWindow = user32.NewProc("AllowSetForegroundWindow")
	titleString              = "班级作业板"
	errorIcon                = uintptr(0x10) // MB_ICONERROR
	infoIcon                 = uintptr(0x40) // MB_ICONINFORMATION
	asfwAny                  = uintptr(0xFFFFFFFF)
)

func messageBox(text string, icon uintptr) {
	textPtr, err := syscall.UTF16PtrFromString(text)
	if err != nil {
		return
	}
	titlePtr, err := syscall.UTF16PtrFromString(titleString)
	if err != nil {
		return
	}
	messageBoxW.Call(0, uintptr(unsafe.Pointer(textPtr)), uintptr(unsafe.Pointer(titlePtr)), icon)
}

func main() {
	executable, err := os.Executable()
	if err != nil {
		messageBox("无法确定软件所在位置：\n"+err.Error(), errorIcon)
		return
	}
	root := filepath.Dir(executable)
	// Prefer the compiled app.pyc whenever it exists.  The classroom package
	// ships only app.pyc; an older app.py left behind (or stale source copy)
	// must not shadow the current bytecode.  A source checkout without app.pyc
	// still runs app.py.
	appPath := filepath.Join(root, "app.pyc")
	if _, err := os.Stat(appPath); err != nil {
		appPath = filepath.Join(root, "app.py")
	}

	// Prefer the portable runtime; fall back to a source checkout's venv.
	pythonPath := filepath.Join(root, "runtime", "pythonw.exe")
	if _, err := os.Stat(pythonPath); err != nil {
		pythonPath = filepath.Join(root, ".venv", "Scripts", "pythonw.exe")
	}
	if _, err := os.Stat(pythonPath); err != nil {
		messageBox("找不到运行环境：runtime\\pythonw.exe\n\n请把压缩包完整解压后再启动，不要删除 runtime 文件夹。", errorIcon)
		return
	}
	if _, err := os.Stat(appPath); err != nil {
		messageBox("找不到 app.pyc 或 app.py。\n\n请重新解压完整压缩包。", errorIcon)
		return
	}

	args := append([]string{appPath}, os.Args[1:]...)
	cmd := exec.Command(pythonPath, args...)
	cmd.Dir = root
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
	// The launcher is started by the user (shortcut / Explorer) and exits right
	// after starting pythonw.  Without this, Windows' foreground lock may reject
	// SetForegroundWindow in the second instance when it tries to raise the
	// existing classic/note window; the user then sees nothing happen unless
	// they launch app.pyc directly.  Calling this before Start grants the child
	// permission; it fails harmlessly if the launcher is not foreground.
	allowSetForegroundWindow.Call(asfwAny)
	if err := cmd.Start(); err != nil {
		messageBox("班级作业板启动失败：\n"+err.Error(), errorIcon)
	}
}
