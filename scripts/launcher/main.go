// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 BD1BWG
//
//go:build windows

// 班级作业板 launcher.
//
// v1.5.1: when the user clicks the shortcut / 班级作业板.exe again while the
// app is already running, this process (started by the user, so it owns the
// foreground permission) finds the existing Python/WinForms window with
// EnumWindows and raises it itself, then exits without spawning a second
// pythonw.  The v1.5.0 approach let the launcher exit immediately and asked the
// freshly spawned pythonw to raise the old window; once the launcher was gone
// Windows' foreground lock could reject the child's SetForegroundWindow and the
// user saw "nothing happened" (especially for minimized/hidden/covered
// classic windows).  If no existing window is found, the launcher starts
// app.pyc (falling back to app.py) with pythonw exactly like v1.5.0.
//
// Every run appends a diagnostic line to
// %LOCALAPPDATA%\ClassHomeworkBoard\launcher.log (os.UserCacheDir() ->
// ClassHomeworkBoard/launcher.log).  Logging failures are ignored, and the log
// is rotated to launcher.log.1 once it exceeds 512 KiB.  The app side also
// appends its own activation/fallback lines to the same file so a user can
// send one log to diagnose real-machine foreground problems.
package main

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"sort"
	"strings"
	"syscall"
	"time"
	"unsafe"
)

const (
	launcherVersion     = "1.6.0"
	appTitle            = "班级作业板"
	launcherLogFileName = "launcher.log"
	launcherLogMaxBytes = 512 * 1024

	// How long a mode switch waits for the old window/process to exit before
	// giving up and degrading to a plain raise (never force-kill the app).
	modeSwitchCloseTimeout = 6 * time.Second
)

// Win32 constants.
const (
	swShow    uintptr = 5
	swRestore uintptr = 9

	asfwAny uintptr = 0xFFFFFFFF

	processQueryLimitedInformation uintptr = 0x1000
	stillActiveExitCode            uint32  = 259 // STILL_ACTIVE

	// GWL_EXSTYLE = -20, expressed as uint32 because the Win32 function takes
	// a 32-bit int and Go constants cannot be negative in a uintptr argument.
	gwlExStyle uintptr = 0xFFFFFFEC
	// GWL_STYLE = -16, same representation.
	gwlStyle uintptr = 0xFFFFFFF0

	wsCaption               uintptr = 0x00C00000
	wsThickFrame            uintptr = 0x00040000
	wsExTopmost             uintptr = 0x00000008
	wsExToolWindow          uintptr = 0x00000080
	wsExAppWindow           uintptr = 0x00040000
	wmClose                 uintptr = 0x0010
	monitorDefaultToNearest uintptr = 2
	smCxScreen              uintptr = 0

	swpNoSize     uintptr = 0x0001
	swpNoMove     uintptr = 0x0002
	swpNoActivate uintptr = 0x0010

	errorIcon uintptr = 0x10 // MB_ICONERROR
)

var (
	user32   = syscall.NewLazyDLL("user32.dll")
	kernel32 = syscall.NewLazyDLL("kernel32.dll")

	procMessageBoxW               = user32.NewProc("MessageBoxW")
	procEnumWindows               = user32.NewProc("EnumWindows")
	procGetWindowTextLengthW      = user32.NewProc("GetWindowTextLengthW")
	procGetWindowTextW            = user32.NewProc("GetWindowTextW")
	procGetClassNameW             = user32.NewProc("GetClassNameW")
	procIsWindow                  = user32.NewProc("IsWindow")
	procIsWindowVisible           = user32.NewProc("IsWindowVisible")
	procIsIconic                  = user32.NewProc("IsIconic")
	procIsZoomed                  = user32.NewProc("IsZoomed")
	procGetWindowRect             = user32.NewProc("GetWindowRect")
	procMonitorFromWindow         = user32.NewProc("MonitorFromWindow")
	procGetMonitorInfoW           = user32.NewProc("GetMonitorInfoW")
	procGetSystemMetrics          = user32.NewProc("GetSystemMetrics")
	procPostMessageW              = user32.NewProc("PostMessageW")
	procShowWindow                = user32.NewProc("ShowWindow")
	procAllowSetForegroundWindow  = user32.NewProc("AllowSetForegroundWindow")
	procBringWindowToTop          = user32.NewProc("BringWindowToTop")
	procSetForegroundWindow       = user32.NewProc("SetForegroundWindow")
	procGetForegroundWindow       = user32.NewProc("GetForegroundWindow")
	procGetWindowThreadProcessID  = user32.NewProc("GetWindowThreadProcessId")
	procAttachThreadInput         = user32.NewProc("AttachThreadInput")
	procSetFocus                  = user32.NewProc("SetFocus")
	procSetWindowPos              = user32.NewProc("SetWindowPos")
	procGetWindowLongPtrW         = user32.NewProc("GetWindowLongPtrW")
	procOpenProcess               = kernel32.NewProc("OpenProcess")
	procCloseHandle               = kernel32.NewProc("CloseHandle")
	procGetExitCodeProcess        = kernel32.NewProc("GetExitCodeProcess")
	procQueryFullProcessImageName = kernel32.NewProc("QueryFullProcessImageNameW")
	procGetCurrentThreadID        = kernel32.NewProc("GetCurrentThreadId")

	hwndTopmost    = ^uintptr(0) // (HWND)-1
	hwndNotTopmost = ^uintptr(1) // (HWND)-2
)

func messageBox(text string, icon uintptr) {
	textPtr, err := syscall.UTF16PtrFromString(text)
	if err != nil {
		return
	}
	titlePtr, err := syscall.UTF16PtrFromString(appTitle)
	if err != nil {
		return
	}
	procMessageBoxW.Call(0, uintptr(unsafe.Pointer(textPtr)), uintptr(unsafe.Pointer(titlePtr)), icon)
}

// ---------------------------------------------------------------------------
// Diagnostic log: %LOCALAPPDATA%\ClassHomeworkBoard\launcher.log
// ---------------------------------------------------------------------------

type launcherLog struct {
	file     *os.File
	path     string
	bytes    int64
	disabled bool
}

var logSink launcherLog

func initLauncherLog() {
	cacheDir, err := os.UserCacheDir()
	if err != nil || strings.TrimSpace(cacheDir) == "" {
		cacheDir = os.Getenv("LOCALAPPDATA")
	}
	cacheDir = strings.TrimSpace(cacheDir)
	if cacheDir == "" {
		return
	}
	dir := filepath.Join(cacheDir, "ClassHomeworkBoard")
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return
	}
	logSink.path = filepath.Join(dir, launcherLogFileName)
	logSink.open()
}

func (l *launcherLog) open() {
	if l.path == "" {
		return
	}
	if info, err := os.Stat(l.path); err == nil && info.Size() > launcherLogMaxBytes {
		l.rotate()
	}
	file, err := os.OpenFile(l.path, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o644)
	if err != nil {
		l.disabled = true
		return
	}
	l.file = file
	if info, err := file.Stat(); err == nil {
		l.bytes = info.Size()
	} else {
		l.bytes = 0
	}
}

func (l *launcherLog) rotate() {
	if l.file != nil {
		_ = l.file.Close()
		l.file = nil
	}
	backup := l.path + ".1"
	_ = os.Remove(backup)
	if err := os.Rename(l.path, backup); err != nil {
		// Rename can fail if another handle is open or the file is locked;
		// truncating in place still keeps the log bounded.
		_ = os.Remove(l.path)
	}
	l.bytes = 0
}

func (l *launcherLog) close() {
	if l.file != nil {
		_ = l.file.Close()
		l.file = nil
	}
}

func (l *launcherLog) printf(format string, args ...any) {
	if l.path == "" || l.disabled {
		return
	}
	if l.file == nil {
		l.open()
		if l.file == nil {
			return
		}
	}
	message := fmt.Sprintf(format, args...)
	message = strings.ReplaceAll(message, "\r", " ")
	message = strings.ReplaceAll(message, "\n", "\\n")
	line := fmt.Sprintf("%s %s\n", time.Now().Format("2006-01-02 15:04:05.000"), message)
	written, err := l.file.WriteString(line)
	if err != nil {
		l.disabled = true
		_ = l.file.Close()
		l.file = nil
		return
	}
	l.bytes += int64(written)
	if l.bytes > launcherLogMaxBytes {
		l.rotate()
		l.open()
	}
}

// ---------------------------------------------------------------------------
// Win32 helpers
// ---------------------------------------------------------------------------

func getWindowText(hwnd uintptr) string {
	length, _, _ := procGetWindowTextLengthW.Call(hwnd)
	if length <= 0 || length > 1024 {
		// Some windows report 0 length even when they have a caption; probe a
		// bounded buffer anyway so hidden/menu-style captions are still seen.
		length = 256
	}
	buffer := make([]uint16, length+1)
	copied, _, _ := procGetWindowTextW.Call(
		hwnd, uintptr(unsafe.Pointer(&buffer[0])), uintptr(len(buffer)),
	)
	if copied == 0 {
		return ""
	}
	return strings.TrimSpace(syscall.UTF16ToString(buffer[:copied]))
}

func getClassName(hwnd uintptr) string {
	buffer := make([]uint16, 256)
	length, _, _ := procGetClassNameW.Call(
		hwnd, uintptr(unsafe.Pointer(&buffer[0])), uintptr(len(buffer)),
	)
	if length == 0 {
		return ""
	}
	return syscall.UTF16ToString(buffer[:length])
}

func getWindowPID(hwnd uintptr) uint32 {
	var pid uint32
	procGetWindowThreadProcessID.Call(hwnd, uintptr(unsafe.Pointer(&pid)))
	return pid
}

func getWindowThreadID(hwnd uintptr) uint32 {
	var pid uint32
	thread, _, _ := procGetWindowThreadProcessID.Call(hwnd, uintptr(unsafe.Pointer(&pid)))
	return uint32(thread)
}

func getCurrentThreadID() uint32 {
	thread, _, _ := procGetCurrentThreadID.Call()
	return uint32(thread)
}

func queryProcessPath(pid uint32) string {
	if pid == 0 {
		return ""
	}
	handle, _, _ := procOpenProcess.Call(processQueryLimitedInformation, 0, uintptr(pid))
	if handle == 0 {
		return ""
	}
	defer procCloseHandle.Call(handle)
	buffer := make([]uint16, 1024)
	size := uint32(len(buffer))
	ok, _, _ := procQueryFullProcessImageName.Call(
		handle, 0, uintptr(unsafe.Pointer(&buffer[0])), uintptr(unsafe.Pointer(&size)),
	)
	if ok == 0 || size == 0 {
		return ""
	}
	return syscall.UTF16ToString(buffer[:size])
}

// processIsAlive checks GetExitCodeProcess rather than merely OpenProcess:
// a terminated process object can linger while another process still holds a
// handle, so OpenProcess alone could look alive after the app really exited.
func processIsAlive(pid uint32) bool {
	if pid == 0 {
		return false
	}
	handle, _, _ := procOpenProcess.Call(processQueryLimitedInformation, 0, uintptr(pid))
	if handle == 0 {
		return false
	}
	defer procCloseHandle.Call(handle)
	var exitCode uint32
	ok, _, _ := procGetExitCodeProcess.Call(handle, uintptr(unsafe.Pointer(&exitCode)))
	if ok == 0 {
		return false
	}
	return exitCode == stillActiveExitCode
}

func isWindow(hwnd uintptr) bool {
	ok, _, _ := procIsWindow.Call(hwnd)
	return ok != 0
}

func isWindowVisible(hwnd uintptr) bool {
	ok, _, _ := procIsWindowVisible.Call(hwnd)
	return ok != 0
}

func isIconic(hwnd uintptr) bool {
	ok, _, _ := procIsIconic.Call(hwnd)
	return ok != 0
}

func showWindow(hwnd uintptr, command uintptr) bool {
	ok, _, _ := procShowWindow.Call(hwnd, command)
	return ok != 0
}

func allowSetForegroundWindow(processID uintptr) bool {
	ok, _, _ := procAllowSetForegroundWindow.Call(processID)
	return ok != 0
}

func bringWindowToTop(hwnd uintptr) bool {
	ok, _, _ := procBringWindowToTop.Call(hwnd)
	return ok != 0
}

func setForegroundWindow(hwnd uintptr) bool {
	ok, _, _ := procSetForegroundWindow.Call(hwnd)
	return ok != 0
}

func getForegroundWindow() uintptr {
	hwnd, _, _ := procGetForegroundWindow.Call()
	return hwnd
}

func attachThreadInput(current, target uint32, attach bool) bool {
	flag := uintptr(0)
	if attach {
		flag = 1
	}
	ok, _, _ := procAttachThreadInput.Call(uintptr(current), uintptr(target), flag)
	return ok != 0
}

func setFocus(hwnd uintptr) {
	procSetFocus.Call(hwnd)
}

func setWindowPos(hwnd, insertAfter uintptr, flags uintptr) bool {
	ok, _, _ := procSetWindowPos.Call(hwnd, insertAfter, 0, 0, 0, 0, flags)
	return ok != 0
}

func windowLong(hwnd, index uintptr) uintptr {
	value, _, _ := procGetWindowLongPtrW.Call(hwnd, index)
	return value
}

func windowStyle(hwnd uintptr) uintptr {
	return windowLong(hwnd, gwlStyle)
}

func windowExStyle(hwnd uintptr) uintptr {
	return windowLong(hwnd, gwlExStyle)
}

type winRect struct {
	left, top, right, bottom int32
}

type monitorInfoW struct {
	cbSize    uint32
	rcMonitor winRect
	rcWork    winRect
	dwFlags   uint32
}

func isZoomedWindow(hwnd uintptr) bool {
	ok, _, _ := procIsZoomed.Call(hwnd)
	return ok != 0
}

func getWindowRect(hwnd uintptr) (winRect, bool) {
	var rect winRect
	ok, _, _ := procGetWindowRect.Call(hwnd, uintptr(unsafe.Pointer(&rect)))
	return rect, ok != 0
}

// monitorWidthForWindow returns the full width of the monitor nearest to the
// window (falling back to the primary screen).  Used only as a conservative
// hint for the frameless desktop-note window: the note is at most about half
// the screen wide, while a classic window is wider (or has a caption/frame).
func monitorWidthForWindow(hwnd uintptr) int32 {
	if hwnd != 0 {
		monitor, _, _ := procMonitorFromWindow.Call(hwnd, monitorDefaultToNearest)
		if monitor != 0 {
			info := monitorInfoW{cbSize: uint32(unsafe.Sizeof(monitorInfoW{}))}
			ok, _, _ := procGetMonitorInfoW.Call(monitor, uintptr(unsafe.Pointer(&info)))
			if ok != 0 {
				if width := info.rcMonitor.right - info.rcMonitor.left; width > 0 {
					return width
				}
			}
		}
	}
	width, _, _ := procGetSystemMetrics.Call(smCxScreen)
	return int32(width)
}

func postCloseMessage(hwnd uintptr) bool {
	ok, _, _ := procPostMessageW.Call(hwnd, wmClose, 0, 0)
	return ok != 0
}

// ---------------------------------------------------------------------------
// Pure matching helpers
// ---------------------------------------------------------------------------

// normalizeMiddleDots maps common middle-dot lookalikes to U+00B7 so titles
// written by different IMEs/locales still match the "<class> · 班级作业板" form.
func normalizeMiddleDots(value string) string {
	replacer := strings.NewReplacer(
		"・", "·", // Katakana middle dot
		"•", "·", // Bullet
		"‧", "·", // Hyphenation point
		"∙", "·", // Bullet operator
	)
	return replacer.Replace(value)
}

// windowTitleMatches reports whether title is the app title or
// "<anything> · <app title>" (with or without spaces around the dot).
// Class names with spaces, full-width parentheses, or extra middle dots are
// accepted because only the suffix after the last "·" is compared.  Browser
// suffixes ("- Microsoft Edge") never match.
func windowTitleMatches(title, app string) bool {
	cleanTitle := strings.TrimSpace(normalizeMiddleDots(title))
	cleanApp := strings.TrimSpace(normalizeMiddleDots(app))
	if cleanTitle == "" || cleanApp == "" {
		return false
	}
	if cleanTitle == cleanApp {
		return true
	}
	index := strings.LastIndex(cleanTitle, "·")
	if index < 0 {
		return false
	}
	return strings.TrimSpace(cleanTitle[index+len("·"):]) == cleanApp
}

func isPythonProcessName(name string) bool {
	return strings.EqualFold(name, "pythonw.exe") || strings.EqualFold(name, "python.exe")
}

func isWinFormsClass(className string) bool {
	trimmed := strings.ToLower(strings.TrimSpace(className))
	return strings.HasPrefix(trimmed, "windowsforms10")
}

func baseName(path string) string {
	cleaned := strings.TrimSpace(strings.Trim(path, `"`))
	cleaned = strings.ReplaceAll(cleaned, "/", `\`)
	if index := strings.LastIndex(cleaned, `\`); index >= 0 {
		cleaned = cleaned[index+1:]
	}
	return cleaned
}

func normalizeWinPath(path string) string {
	cleaned := strings.TrimSpace(strings.Trim(path, `"`))
	if cleaned == "" {
		return ""
	}
	cleaned = strings.ReplaceAll(cleaned, "/", `\`)
	if strings.HasPrefix(cleaned, `\\?\`) {
		cleaned = cleaned[4:]
	}
	return filepath.Clean(cleaned)
}

func samePath(left, right string) bool {
	normalizedLeft := normalizeWinPath(left)
	normalizedRight := normalizeWinPath(right)
	return normalizedLeft != "" && strings.EqualFold(normalizedLeft, normalizedRight)
}

func sameDir(left, right string) bool {
	normalizedLeft := normalizeWinPath(left)
	normalizedRight := normalizeWinPath(right)
	if normalizedLeft == "" || normalizedRight == "" {
		return false
	}
	return strings.EqualFold(filepath.Dir(normalizedLeft), filepath.Dir(normalizedRight))
}

// ---------------------------------------------------------------------------
// Display-mode detection and explicit mode arguments (v1.5.1 mode switch)
// ---------------------------------------------------------------------------

// requestedModeFromArgs returns the explicitly requested display mode, or ""
// when the shortcut/command line did not force one.  The precedence matches
// app.py (“--classic“ wins over “--desktop“ when both are present).
// Without an explicit mode the launcher only raises an existing window and
// never switches modes, preserving the v1.5.1 "just open/raise it" behaviour.
func requestedModeFromArgs(args []string) string {
	classic, desktop := false, false
	for _, arg := range args {
		switch arg {
		case "--classic":
			classic = true
		case "--desktop":
			desktop = true
		}
	}
	if classic {
		return "classic"
	}
	if desktop {
		return "desktop"
	}
	return ""
}

// isDialogWindowClass reports whether the window is a standard Win32 dialog
// (MessageBox, file dialog, ...).  Such a #32770 window must never be closed
// for a mode switch; the launcher only raises it so the user can answer it.
func isDialogWindowClass(className string) bool {
	return strings.TrimSpace(className) == "#32770"
}

// classifyWindowModeValues is the pure decision table behind
// classifyWindowMode (unit-testable on any Windows build):
//
//	classic:  WS_CAPTION + WS_THICKFRAME (title bar + resizable), not a
//	          WS_EX_TOOLWINDOW.
//	desktop:  frameless (neither WS_CAPTION nor WS_THICKFRAME), not maximized,
//	          and either WS_EX_TOOLWINDOW (the note hides its taskbar button)
//	          or at most half the monitor's width (notes are 480/620/800 wide).
//	unknown:  anything else -- borderless fullscreen (a fullscreen classic
//	          window uses FormBorderStyle=None + Maximized), partial frames,
//	          framed tool windows, wide frameless windows.  Unknown always
//	          degrades to raising the existing window; we never risk killing a
//	          window whose mode we cannot prove.
func classifyWindowModeValues(style, exStyle uintptr, zoomed bool, width, monitorWidth int32) (mode, reason string) {
	caption := style&wsCaption != 0
	thickFrame := style&wsThickFrame != 0
	toolWindow := exStyle&wsExToolWindow != 0

	switch {
	case caption && thickFrame && !toolWindow:
		return "classic", "framed"
	case caption || thickFrame:
		// Only one of caption/thickframe, or a framed tool window: not the
		// normal classic window and not the frameless note.
		return "unknown", "partial-frame-or-toolwindow"
	case zoomed:
		// Borderless maximized: pywebview fullscreen (classic mode) or some
		// other special window.  Cannot tell mode apart safely.
		return "unknown", "borderless-maximized"
	case toolWindow:
		if width > 0 && monitorWidth > 0 && width <= monitorWidth {
			return "desktop", "frameless-toolwindow"
		}
		return "unknown", "toolwindow-invalid-geometry"
	case width > 0 && monitorWidth > 0 && width <= monitorWidth/2:
		return "desktop", "frameless-half-width"
	default:
		return "unknown", "wide-frameless"
	}
}

// classifyWindowMode inspects the real window style/geometry and returns the
// detected mode ("desktop", "classic" or "unknown") plus a diagnostic detail
// string recorded in launcher.log.
func classifyWindowMode(hwnd uintptr) (mode, detail string) {
	style := windowStyle(hwnd)
	exStyle := windowExStyle(hwnd)
	zoomed := isZoomedWindow(hwnd)
	rect, hasRect := getWindowRect(hwnd)
	var width, height int32
	if hasRect {
		width = rect.right - rect.left
		height = rect.bottom - rect.top
	}
	monitorWidth := monitorWidthForWindow(hwnd)
	mode, reason := classifyWindowModeValues(style, exStyle, zoomed, width, monitorWidth)
	detail = fmt.Sprintf(
		"style=0x%X exstyle=0x%X caption=%v thickframe=%v toolwindow=%v appwindow=%v zoomed=%v width=%d height=%d monitorWidth=%d reason=%s",
		style, exStyle,
		style&wsCaption != 0,
		style&wsThickFrame != 0,
		exStyle&wsExToolWindow != 0,
		exStyle&wsExAppWindow != 0,
		zoomed, width, height, monitorWidth, reason,
	)
	return mode, detail
}

// ---------------------------------------------------------------------------
// Window discovery and ranking
// ---------------------------------------------------------------------------

type windowInfo struct {
	hwnd     uintptr
	title    string
	class    string
	pid      uint32
	procPath string
	procName string
	visible  bool
	iconic   bool
	index    int
	score    int
}

type matchContext struct {
	selfPID        uint32
	selfExe        string
	expectedPython string
	appName        string
}

type windowEnumContext struct {
	matchContext
	procCache map[uint32]string
	windows   []windowInfo
}

func enumerateTopLevelWindows(ctx *windowEnumContext) {
	callback := syscall.NewCallback(func(hwnd uintptr, _ uintptr) uintptr {
		pid := getWindowPID(hwnd)
		procPath, cached := ctx.procCache[pid]
		if !cached {
			procPath = queryProcessPath(pid)
			ctx.procCache[pid] = procPath
		}
		ctx.windows = append(ctx.windows, windowInfo{
			hwnd:     hwnd,
			title:    getWindowText(hwnd),
			class:    getClassName(hwnd),
			pid:      pid,
			procPath: procPath,
			procName: baseName(procPath),
			visible:  isWindowVisible(hwnd),
			iconic:   isIconic(hwnd),
			index:    len(ctx.windows),
		})
		// Returning 1 continues the enumeration; the callback must never
		// block or panic.
		return 1
	})
	procEnumWindows.Call(callback, 0)
	runtime.KeepAlive(callback)
}

// windowMatchScore ranks a top-level window as this app's own window (0 = not
// a match):
//
//	title match + pythonw/python process            -> 90 (+5 if visible)
//	title match + restricted process, WinForms class -> 90 (+5 if visible)
//	title match with unknown process and class       -> 50 (+5 if visible)
//	no title match, same runtime python + WinForms   -> 70 (+5 if visible)
//	no title match, runtime unknown, python+WinForms -> 60 (empty/app title)
//
// Title matching is strict (exact title or "<class> · 班级作业板" suffix):
// a browser tab or Explorer folder that merely contains the app name is
// rejected, and even a window with the exact title is rejected when its
// process is a known non-Python program (Edge, Explorer, editor, installer,
// the launcher's own message box, ...).  The fallback for an empty or changed
// page title requires both a pythonw/python process and a WinForms class, and
// normally the same runtime path the launcher starts, so an unrelated Python
// GUI app is never stolen.  Visible windows get +5.
func windowMatchScore(window *windowInfo, ctx *matchContext) int {
	if window.hwnd == 0 {
		return 0
	}
	if ctx.selfPID != 0 && window.pid == ctx.selfPID {
		return 0
	}
	if ctx.selfExe != "" && window.procPath != "" && samePath(window.procPath, ctx.selfExe) {
		return 0
	}

	title := strings.TrimSpace(normalizeMiddleDots(window.title))
	processKnown := window.procName != ""
	classKnown := strings.TrimSpace(window.class) != ""
	pythonProcess := isPythonProcessName(window.procName)
	expectedRuntime := pythonProcess && ctx.expectedPython != "" &&
		(samePath(window.procPath, ctx.expectedPython) || sameDir(window.procPath, ctx.expectedPython))
	winForms := isWinFormsClass(window.class)
	titleMatch := windowTitleMatches(title, ctx.appName)
	titleContains := ctx.appName != "" && strings.Contains(title, ctx.appName)

	score := 0
	switch {
	case titleMatch:
		switch {
		case pythonProcess && winForms:
			score = 90
		case pythonProcess:
			// A pythonw/python window that is not WinForms (e.g. the app's
			// #32770 message box or an older Tk window) still matches the
			// title, but ranks below the WinForms main window so a modal
			// dialog does not shadow it.  Mode switching skips #32770.
			score = 85
		case !processKnown && winForms:
			// Process query can fail for restricted processes; a WinForms
			// class plus the exact/suffix title is strong enough.
			score = 90
		case !processKnown && !classKnown:
			// Both queries failed: the title suffix is the only signal, so
			// keep it as a last resort.
			score = 50
		default:
			// Known non-Python program (Edge tab, Explorer folder, editor,
			// installer, the launcher's own dialog, ...).
			return 0
		}
	case pythonProcess && winForms && expectedRuntime:
		// The app's own runtime whose page title is empty or was changed.
		score = 70
	case pythonProcess && winForms && ctx.expectedPython == "" && (title == "" || titleContains):
		// Runtime path unavailable (e.g. custom source checkout): fall back
		// to python + WinForms, but only when nothing contradicts it.
		score = 60
	default:
		return 0
	}
	if window.visible {
		score += 5
	}
	return score
}

// findExistingWindow enumerates top-level windows and returns the best match.
// It also logs diagnostic candidates (anything that looks related to the app)
// so a user-reported failure can be diagnosed from launcher.log alone.
func findExistingWindow(ctx *matchContext) (windowInfo, bool) {
	enumCtx := &windowEnumContext{
		matchContext: *ctx,
		procCache:    make(map[uint32]string),
	}
	enumerateTopLevelWindows(enumCtx)
	windows := enumCtx.windows

	var best *windowInfo
	for index := range windows {
		window := &windows[index]
		window.score = windowMatchScore(window, ctx)
		if window.score <= 0 {
			continue
		}
		if best == nil ||
			window.score > best.score ||
			(window.score == best.score && window.visible && !best.visible) ||
			(window.score == best.score && window.visible == best.visible && window.index < best.index) {
			best = window
		}
	}

	// Diagnostic candidates: matching titles, Python/WinForms windows and
	// anything that looks like another program carrying the app name.
	diagnostics := make([]windowInfo, 0, 16)
	for _, window := range windows {
		relevant := window.score > 0 ||
			windowTitleMatches(window.title, ctx.appName) ||
			strings.Contains(window.title, ctx.appName) ||
			isPythonProcessName(window.procName) ||
			isWinFormsClass(window.class)
		if relevant {
			diagnostics = append(diagnostics, window)
		}
	}
	sort.SliceStable(diagnostics, func(i, j int) bool {
		if diagnostics[i].score != diagnostics[j].score {
			return diagnostics[i].score > diagnostics[j].score
		}
		return diagnostics[i].index < diagnostics[j].index
	})
	selectedHWND := uintptr(0)
	if best != nil {
		selectedHWND = best.hwnd
	}
	logSink.printf(
		"event=enum total=%d relevant=%d selected=0x%X",
		len(windows), len(diagnostics), selectedHWND,
	)
	const maxDiagnostics = 40
	for index, window := range diagnostics {
		if index >= maxDiagnostics {
			logSink.printf("event=enum-truncated remaining=%d", len(diagnostics)-maxDiagnostics)
			break
		}
		logSink.printf(
			"event=candidate hwnd=0x%X pid=%d proc=%q class=%q title=%q visible=%v iconic=%v score=%d selected=%v",
			window.hwnd, window.pid, window.procPath, window.class, window.title,
			window.visible, window.iconic, window.score, window.hwnd == selectedHWND,
		)
	}
	if best == nil {
		return windowInfo{}, false
	}
	return *best, true
}

// findDialogWindowForProcess reports whether pid owns any visible (or hidden)
// top-level #32770 dialog.  A modal MessageBox/file dialog can keep the app's
// message loop busy or block a clean WM_CLOSE shutdown, so when one is present
// a mode switch degrades to raising the app instead of closing it.
func findDialogWindowForProcess(pid uint32) (uintptr, bool) {
	if pid == 0 {
		return 0, false
	}
	enumCtx := &windowEnumContext{
		procCache: make(map[uint32]string),
	}
	enumerateTopLevelWindows(enumCtx)
	for _, window := range enumCtx.windows {
		if window.pid == pid && isDialogWindowClass(window.class) {
			return window.hwnd, true
		}
	}
	return 0, false
}

// ---------------------------------------------------------------------------
// Foreground activation
// ---------------------------------------------------------------------------

type activationResult struct {
	wasForeground   bool
	minimized       bool
	wasVisible      bool
	showCommand     uintptr
	allowForeground bool
	bringToTop      bool
	setForeground   bool
	foreground      bool
	forceAttempted  bool
	forceResult     bool
	attachedThreads []uint32
	raised          bool
	raiseMethod     string
	restored        bool
	stillMinimized  bool
	nowVisible      bool
	revealed        bool
	success         bool
	reason          string
}

func forceForegroundWindow(hwnd uintptr) (bool, []uint32) {
	current := getCurrentThreadID()
	foreground := getForegroundWindow()
	var foregroundThread, targetThread uint32
	if foreground != 0 {
		foregroundThread = getWindowThreadID(foreground)
	}
	targetThread = getWindowThreadID(hwnd)

	attached := make([]uint32, 0, 2)
	for _, thread := range []uint32{foregroundThread, targetThread} {
		if thread == 0 || thread == current {
			continue
		}
		duplicate := false
		for _, existing := range attached {
			if existing == thread {
				duplicate = true
				break
			}
		}
		if duplicate {
			continue
		}
		if attachThreadInput(current, thread, true) {
			attached = append(attached, thread)
		}
	}
	bringWindowToTop(hwnd)
	setForegroundWindow(hwnd)
	setFocus(hwnd)
	for index := len(attached) - 1; index >= 0; index-- {
		attachThreadInput(current, attached[index], false)
	}
	return getForegroundWindow() == hwnd, attached
}

// raiseWindowToTop raises a covered window without changing its permanent
// topmost state: a brief HWND_TOPMOST -> HWND_NOTOPMOST round trip works even
// when the foreground lock refuses SetForegroundWindow.  A window that is
// already topmost is simply brought to the top of the topmost band.
func raiseWindowToTop(hwnd uintptr) (bool, string) {
	if windowExStyle(hwnd)&wsExTopmost != 0 {
		if bringWindowToTop(hwnd) {
			return true, "already-topmost"
		}
		return false, "already-topmost-bring-failed"
	}
	flags := swpNoMove | swpNoSize | swpNoActivate
	raised := setWindowPos(hwnd, hwndTopmost, flags)
	dropped := setWindowPos(hwnd, hwndNotTopmost, flags)
	if raised && dropped {
		return true, "topmost-roundtrip"
	}
	if raised && !dropped {
		// Never leave the window pinned permanently; retry dropping topmost.
		if setWindowPos(hwnd, hwndNotTopmost, flags) {
			return true, "topmost-roundtrip"
		}
		return false, "topmost-roundtrip-drop-failed"
	}
	return false, "topmost-roundtrip-failed"
}

func activateWindow(window windowInfo) activationResult {
	result := activationResult{}
	hwnd := window.hwnd
	if !isWindow(hwnd) {
		result.reason = "invalid-window"
		return result
	}

	result.wasForeground = getForegroundWindow() == hwnd
	result.wasVisible = isWindowVisible(hwnd)
	result.minimized = isIconic(hwnd)
	if result.minimized {
		result.showCommand = swRestore
	} else {
		result.showCommand = swShow
	}
	// Restore only when minimized so maximized/fullscreen classic windows keep
	// their state; SW_SHOW also reveals a hidden window.
	showWindow(hwnd, result.showCommand)
	result.allowForeground = allowSetForegroundWindow(asfwAny)
	result.bringToTop = bringWindowToTop(hwnd)
	result.setForeground = setForegroundWindow(hwnd)
	result.foreground = getForegroundWindow() == hwnd

	if !result.foreground {
		result.forceAttempted = true
		result.forceResult, result.attachedThreads = forceForegroundWindow(hwnd)
		result.foreground = getForegroundWindow() == hwnd
	}
	if !result.foreground {
		result.raised, result.raiseMethod = raiseWindowToTop(hwnd)
		if getForegroundWindow() == hwnd {
			result.foreground = true
		}
	}

	result.stillMinimized = isIconic(hwnd)
	result.restored = result.minimized && !result.stillMinimized
	result.nowVisible = isWindowVisible(hwnd)
	result.revealed = !result.wasVisible && result.nowVisible
	// A bare SW_RESTORE that neither gains foreground nor raises the window is
	// not enough: a covered restored window looks like "nothing happened".
	// Hidden -> visible counts as success because the user could not see the
	// window before at all.
	result.success = result.foreground || result.raised || result.revealed
	switch {
	case result.foreground && result.wasForeground:
		result.reason = "foreground-already"
	case result.foreground:
		result.reason = "foreground"
	case result.raised:
		result.reason = "raised:" + result.raiseMethod
	case result.revealed:
		result.reason = "revealed"
	default:
		result.reason = "not-foreground-or-raised"
	}
	return result
}

// ---------------------------------------------------------------------------
// Path resolution and process launch
// ---------------------------------------------------------------------------

func resolvePythonPath(root string) string {
	candidates := []string{
		filepath.Join(root, "runtime", "pythonw.exe"),
		filepath.Join(root, ".venv", "Scripts", "pythonw.exe"),
	}
	for _, candidate := range candidates {
		if info, err := os.Stat(candidate); err == nil && !info.IsDir() {
			return candidate
		}
	}
	return ""
}

func resolveAppPath(root string) string {
	appPath := filepath.Join(root, "app.pyc")
	if info, err := os.Stat(appPath); err == nil && !info.IsDir() {
		return appPath
	}
	appPath = filepath.Join(root, "app.py")
	if info, err := os.Stat(appPath); err == nil && !info.IsDir() {
		return appPath
	}
	return ""
}

// ---------------------------------------------------------------------------
// Mode switch: gracefully close the existing window, then start the new mode
// ---------------------------------------------------------------------------

type closeOutcome struct {
	status      string // "closed", "timeout", "post-failed"
	windowGone  bool
	processGone bool
	elapsed     time.Duration
}

// waitForWindowAndProcessClosed polls until both the target window and its
// process are gone (or timeout).  The process check matters because the app
// holds the single-instance mutex until it exits; spawning the new instance
// only after both are gone keeps the restart deterministic and guarantees
// there is never a second pythonw running alongside a live old one.
func waitForWindowAndProcessClosed(hwnd uintptr, pid uint32, timeout time.Duration) (windowGone, processGone bool, elapsed time.Duration, timedOut bool) {
	start := time.Now()
	deadline := start.Add(timeout)
	for {
		windowGone = !isWindow(hwnd)
		processGone = pid == 0 || !processIsAlive(pid)
		elapsed = time.Since(start)
		if windowGone && processGone {
			return windowGone, processGone, elapsed, false
		}
		if !time.Now().Before(deadline) {
			return windowGone, processGone, elapsed, true
		}
		time.Sleep(100 * time.Millisecond)
	}
}

// performModeSwitch posts WM_CLOSE to the existing window (graceful close,
// never TerminateProcess) and waits up to modeSwitchCloseTimeout for the
// window and its process to exit.  On timeout it does not kill anything: the
// caller degrades to raising the old window.
func performModeSwitch(window windowInfo, requested, current, detail string) closeOutcome {
	logSink.printf(
		"event=mode-switch hwnd=0x%X action=close-and-restart current=%q requested=%q detail=%q",
		window.hwnd, current, requested, detail,
	)
	if !isWindow(window.hwnd) {
		logSink.printf(
			"event=close-existing hwnd=0x%X result=false reason=%q current=%q requested=%q",
			window.hwnd, "window-gone", current, requested,
		)
		processGone := window.pid == 0 || !processIsAlive(window.pid)
		return closeOutcome{status: "closed", windowGone: true, processGone: processGone}
	}
	posted := postCloseMessage(window.hwnd)
	logSink.printf(
		"event=close-existing hwnd=0x%X result=%v current=%q requested=%q",
		window.hwnd, posted, current, requested,
	)
	if !posted {
		logSink.printf(
			"event=mode-switch fallback=%q reason=%q hwnd=0x%X current=%q requested=%q",
			"raise-existing", "post-close-failed", window.hwnd, current, requested,
		)
		return closeOutcome{status: "post-failed"}
	}
	windowGone, processGone, elapsed, timedOut := waitForWindowAndProcessClosed(
		window.hwnd, window.pid, modeSwitchCloseTimeout,
	)
	outcome := closeOutcome{
		windowGone:  windowGone,
		processGone: processGone,
		elapsed:     elapsed,
	}
	if timedOut {
		logSink.printf(
			"event=mode-switch timeout elapsedMs=%d windowGone=%v processGone=%v action=%q current=%q requested=%q",
			elapsed.Milliseconds(), windowGone, processGone, "degrade-raise", current, requested,
		)
		outcome.status = "timeout"
		return outcome
	}
	logSink.printf(
		"event=closed hwnd=0x%X pid=%d elapsedMs=%d windowGone=%v processGone=%v current=%q requested=%q",
		window.hwnd, window.pid, elapsed.Milliseconds(), windowGone, processGone, current, requested,
	)
	outcome.status = "closed"
	return outcome
}

// spawnNewInstance starts pythonw with app.pyc (or app.py) and the forwarded
// arguments, granting foreground permission first.  The reason is recorded in
// launcher.log ("no-existing-window", "existing-not-activated", "mode-switch",
// "mode-switch-timeout", "mode-switch-post-failed").
func spawnNewInstance(root, pythonPath, appPath string, forwardedArgs []string, reason string) (int, error) {
	args := append([]string{appPath}, forwardedArgs...)
	cmd := exec.Command(pythonPath, args...)
	cmd.Dir = root
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
	// Grant the child foreground permission as well.  The launcher still exits
	// right after Start; this helps the classic/note window come to the front
	// during startup.  It fails harmlessly if the launcher is not foreground.
	allowed := allowSetForegroundWindow(asfwAny)
	logSink.printf(
		"event=spawn exe=%q args=%q dir=%q allowForeground=%v reason=%q",
		pythonPath, args, root, allowed, reason,
	)
	if err := cmd.Start(); err != nil {
		logSink.printf("event=spawn-failed err=%v reason=%q", err, reason)
		return 0, err
	}
	childPID := 0
	if cmd.Process != nil {
		childPID = cmd.Process.Pid
		_ = cmd.Process.Release()
	}
	logSink.printf(
		"event=spawned pid=%d app=%q args=%q exit=0 reason=%q",
		childPID, appPath, forwardedArgs, reason,
	)
	return childPID, nil
}

func main() {
	initLauncherLog()
	defer logSink.close()

	executable, err := os.Executable()
	if err != nil {
		logSink.printf("event=fatal cannot-resolve-executable err=%v", err)
		messageBox("无法确定软件所在位置：\n"+err.Error(), errorIcon)
		return
	}
	root := filepath.Dir(executable)
	cwd, _ := os.Getwd()
	logSink.printf(
		"===== event=start version=%s pid=%d exe=%q cwd=%q args=%q",
		launcherVersion, os.Getpid(), executable, cwd, os.Args[1:],
	)
	requestedMode := requestedModeFromArgs(os.Args[1:])
	logSink.printf("event=args explicitMode=%q", requestedMode)

	pythonPath := resolvePythonPath(root)
	appPath := resolveAppPath(root)
	logSink.printf("event=paths root=%q python=%q app=%q", root, pythonPath, appPath)

	// 1) An already-running instance: raise it directly from this foreground
	//    launcher.  This is the fix for "clicking the shortcut does nothing":
	//    the launcher still owns the foreground permission, and the topmost
	//    round-trip works even if Windows refuses SetForegroundWindow.
	//    With an explicit --classic/--desktop argument we additionally switch
	//    display mode when the running window is provably in the other mode:
	//    close it gracefully (WM_CLOSE), wait for exit and start the requested
	//    mode.  Without an explicit argument we only raise and never switch.
	spawnReason := "no-existing-window"
	resultTag := "activated-existing"
	matchCtx := &matchContext{
		selfPID:        uint32(os.Getpid()),
		selfExe:        executable,
		expectedPython: pythonPath,
		appName:        appTitle,
	}
	if window, found := findExistingWindow(matchCtx); found {
		logSink.printf(
			"event=window-found hwnd=0x%X pid=%d proc=%q class=%q title=%q visible=%v iconic=%v score=%d",
			window.hwnd, window.pid, window.procPath, window.class, window.title,
			window.visible, window.iconic, window.score,
		)
		skipExistingActivation := false
		if requestedMode != "" {
			if isDialogWindowClass(window.class) {
				// Never close a modal #32770 dialog for a mode switch; just
				// bring it up so the user can answer it.
				logSink.printf(
					"event=mode-switch skipped hwnd=0x%X requested=%q reason=%q class=%q",
					window.hwnd, requestedMode, "dialog-window", window.class,
				)
			} else {
				currentMode, detail := classifyWindowMode(window.hwnd)
				logSink.printf(
					"event=mode-check hwnd=0x%X requested=%q current=%q detail=%q",
					window.hwnd, requestedMode, currentMode, detail,
				)
				switch {
				case currentMode == "unknown":
					// Borderless fullscreen, partial frame, wide frameless
					// window, ...: cannot prove the mode, so never risk
					// closing it.  Just raise it.
					logSink.printf(
						"event=mode-switch skipped hwnd=0x%X requested=%q reason=%q current=%q",
						window.hwnd, requestedMode, "current-mode-unknown", currentMode,
					)
				case currentMode == requestedMode:
					logSink.printf(
						"event=mode-switch skipped hwnd=0x%X requested=%q reason=%q current=%q",
						window.hwnd, requestedMode, "already-in-requested-mode", currentMode,
					)
				case pythonPath == "" || appPath == "":
					// The old instance is running but we cannot start a
					// replacement (runtime/app missing): keep the old window
					// rather than closing it into a failed restart.
					logSink.printf(
						"event=mode-switch skipped hwnd=0x%X requested=%q reason=%q current=%q",
						window.hwnd, requestedMode, "spawn-target-missing", currentMode,
					)
				default:
					// A modal #32770 dialog of the same process (even if
					// the WinForms main window was selected) must not be
					// closed out from under the user.
					if dialogHWND, hasDialog := findDialogWindowForProcess(window.pid); hasDialog {
						logSink.printf(
							"event=mode-switch skipped hwnd=0x%X requested=%q reason=%q class=%q dialogHwnd=0x%X current=%q",
							window.hwnd, requestedMode, "dialog-window", "#32770", dialogHWND, currentMode,
						)
					} else {
						outcome := performModeSwitch(window, requestedMode, currentMode, detail)
						switch outcome.status {
						case "closed":
							skipExistingActivation = true
							spawnReason = "mode-switch"
						case "timeout":
							spawnReason = "mode-switch-timeout"
							resultTag = "mode-switch-timeout-raised-existing"
						case "post-failed":
							spawnReason = "mode-switch-post-failed"
							resultTag = "mode-switch-post-failed-raised-existing"
						}
					}
				}
			}
		}
		if !skipExistingActivation {
			result := activateWindow(window)
			logSink.printf(
				"event=activate hwnd=0x%X wasForeground=%v minimized=%v wasVisible=%v show=%d allow=%v bringToTop=%v setForeground=%v foreground=%v forceAttempted=%v forceResult=%v attached=%v raised=%v raiseMethod=%q restored=%v stillMinimized=%v nowVisible=%v revealed=%v success=%v reason=%q",
				window.hwnd, result.wasForeground, result.minimized, result.wasVisible,
				result.showCommand, result.allowForeground, result.bringToTop,
				result.setForeground, result.foreground, result.forceAttempted,
				result.forceResult, result.attachedThreads, result.raised,
				result.raiseMethod, result.restored, result.stillMinimized,
				result.nowVisible, result.revealed, result.success, result.reason,
			)
			if result.success {
				logSink.printf("event=result %s exit=0 spawn=no hwnd=0x%X", resultTag, window.hwnd)
				return
			}
			logSink.printf("event=result existing-window-not-activated; falling-back-to-spawn hwnd=0x%X", window.hwnd)
		} else {
			logSink.printf(
				"event=existing-window-closed-for-mode-switch hwnd=0x%X requested=%q",
				window.hwnd, requestedMode,
			)
		}
	} else {
		logSink.printf("event=window-not-found; starting new instance")
	}

	// 2) No existing window, mode switch closed the old one, or it could not be
	//    raised: start a new instance (or the requested mode).
	if pythonPath == "" {
		logSink.printf("event=error missing-python root=%q", root)
		messageBox("找不到运行环境：runtime\\pythonw.exe\n\n请把压缩包完整解压后再启动，不要删除 runtime 文件夹。", errorIcon)
		return
	}
	if appPath == "" {
		logSink.printf("event=error missing-app root=%q", root)
		messageBox("找不到 app.pyc 或 app.py。\n\n请重新解压完整压缩包。", errorIcon)
		return
	}

	childPID, startErr := spawnNewInstance(root, pythonPath, appPath, os.Args[1:], spawnReason)
	if startErr != nil {
		logSink.printf("event=result spawn-failed exit=0 spawn=no reason=%q", spawnReason)
		messageBox("班级作业板启动失败：\n"+startErr.Error(), errorIcon)
		return
	}
	switch spawnReason {
	case "mode-switch":
		logSink.printf(
			"event=result mode-switch-restarted exit=0 spawn=yes pid=%d requested=%q args=%q",
			childPID, requestedMode, os.Args[1:],
		)
	case "mode-switch-timeout", "mode-switch-post-failed":
		logSink.printf(
			"event=result mode-switch-fallback-restarted exit=0 spawn=yes pid=%d requested=%q reason=%q",
			childPID, requestedMode, spawnReason,
		)
	}
}
