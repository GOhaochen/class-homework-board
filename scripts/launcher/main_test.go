// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 BD1BWG
//
//go:build windows

// Tests for the v1.5.1 launcher.  Pure matching tests run on any Windows host;
// the activation tests create real Win32 windows in the test process and can
// be run under Wine:
//
//	GO111MODULE=off GOOS=windows GOARCH=amd64 CGO_ENABLED=0 \
//	  go test -c -o /tmp/launcher_test.exe .
//	wine /tmp/launcher_test.exe -test.v
package main

import (
	"os"
	"runtime"
	"syscall"
	"testing"
	"time"
	"unsafe"
)

const (
	testWsOverlappedWindow = 0x00CF0000
	testWsVisible          = 0x10000000
	testSwShowNormal       = 1
	testSwShowMinimized    = 2
	testSwShowMaximized    = 3

	wsPopup       uintptr = 0x80000000
	wsSysMenu     uintptr = 0x00080000
	wsMinimizeBox uintptr = 0x00020000
)

var (
	testProcRegisterClassExW = user32.NewProc("RegisterClassExW")
	testProcCreateWindowExW  = user32.NewProc("CreateWindowExW")
	testProcDefWindowProcW   = user32.NewProc("DefWindowProcW")
	testProcDestroyWindow    = user32.NewProc("DestroyWindow")
	testProcPostQuitMessage  = user32.NewProc("PostQuitMessage")
	testProcIsZoomed         = user32.NewProc("IsZoomed")
	testProcGetModuleHandleW = kernel32.NewProc("GetModuleHandleW")
	testProcGetMessageW      = user32.NewProc("GetMessageW")
	testProcTranslateMessage = user32.NewProc("TranslateMessage")
	testProcDispatchMessageW = user32.NewProc("DispatchMessageW")
)

type testMsg struct {
	hwnd    uintptr
	message uint32
	wParam  uintptr
	lParam  uintptr
	time    uint32
	ptX     int32
	ptY     int32
}

type testWndClassExW struct {
	cbSize        uint32
	style         uint32
	lpfnWndProc   uintptr
	cbClsExtra    int32
	cbWndExtra    int32
	hInstance     uintptr
	hIcon         uintptr
	hCursor       uintptr
	hbrBackground uintptr
	lpszMenuName  *uint16
	lpszClassName *uint16
	hIconSm       uintptr
}

var testWindowClasses = map[string]bool{}

func testWndProc(hwnd, message, wParam, lParam uintptr) uintptr {
	switch uint32(message) {
	case 0x0010: // WM_CLOSE: graceful destroy, like the real app
		testProcDestroyWindow.Call(hwnd)
		return 0
	case 0x0002: // WM_DESTROY
		testProcPostQuitMessage.Call(0)
		return 0
	}
	ret, _, _ := testProcDefWindowProcW.Call(hwnd, message, wParam, lParam)
	return ret
}

func createTestWindow(t *testing.T, className, title string, exStyle, style uintptr) uintptr {
	t.Helper()
	runtime.LockOSThread()
	hInstance, _, _ := testProcGetModuleHandleW.Call(0)
	classPtr, err := syscall.UTF16PtrFromString(className)
	if err != nil {
		t.Fatalf("UTF16PtrFromString(class): %v", err)
	}
	if !testWindowClasses[className] {
		var wc testWndClassExW
		wc.cbSize = uint32(unsafe.Sizeof(wc))
		wc.style = 0x0003
		wc.lpfnWndProc = syscall.NewCallback(testWndProc)
		wc.hInstance = hInstance
		wc.hbrBackground = 6
		wc.lpszClassName = classPtr
		atom, _, _ := testProcRegisterClassExW.Call(uintptr(unsafe.Pointer(&wc)))
		if atom == 0 {
			t.Fatalf("RegisterClassExW(%q) failed", className)
		}
		testWindowClasses[className] = true
	}
	titlePtr, err := syscall.UTF16PtrFromString(title)
	if err != nil {
		t.Fatalf("UTF16PtrFromString(title): %v", err)
	}
	hwnd, _, _ := testProcCreateWindowExW.Call(
		exStyle,
		uintptr(unsafe.Pointer(classPtr)),
		uintptr(unsafe.Pointer(titlePtr)),
		style,
		120, 120, 480, 320,
		0, 0, hInstance, 0,
	)
	if hwnd == 0 {
		t.Fatalf("CreateWindowExW(%q, %q) failed", className, title)
	}
	t.Cleanup(func() {
		testProcDestroyWindow.Call(hwnd)
	})
	return hwnd
}

func TestWindowTitleMatches(t *testing.T) {
	accepted := []string{
		"班级作业板",
		" 班级作业板 ",
		"高一(3)班 · 班级作业板",
		"高一(3)班·班级作业板",
		"高一（3）班 · 班级作业板",
		"高一 3 班 ·  班级作业板 ",
		"高一 · 2 班 · 班级作业板",
		"· 班级作业板",
		"·班级作业板",
		"高一・3班・班级作业板",
		"班级作业板 · 班级作业板",
	}
	for _, title := range accepted {
		if !windowTitleMatches(title, appTitle) {
			t.Errorf("windowTitleMatches(%q) = false, want true", title)
		}
	}
	rejected := []string{
		"",
		"   ",
		"班级作业板2",
		"我的班级作业板",
		"高一(3)班",
		"班级作业板 · 副本",
		"班级作业板 - 记事本",
		"高一(3)班 · 班级作业板 - Microsoft Edge",
		"高一(3)班 · 道法作业",
	}
	for _, title := range rejected {
		if windowTitleMatches(title, appTitle) {
			t.Errorf("windowTitleMatches(%q) = true, want false", title)
		}
	}
	if windowTitleMatches("班级作业板", "") {
		t.Error("empty app title must not match")
	}
}

func scoreFor(title, class, procPath string, visible bool, expectedPython string) int {
	w := windowInfo{
		hwnd:     0x100,
		title:    title,
		class:    class,
		pid:      1234,
		procPath: procPath,
		procName: baseName(procPath),
		visible:  visible,
	}
	ctx := &matchContext{
		selfPID:        999,
		selfExe:        `C:\CHB\班级作业板.exe`,
		expectedPython: expectedPython,
		appName:        appTitle,
	}
	return windowMatchScore(&w, ctx)
}

func TestWindowMatchScore(t *testing.T) {
	const (
		runtimePython = `C:\CHB\runtime\pythonw.exe`
		otherPython   = `C:\Other\runtime\pythonw.exe`
		winForms      = "WindowsForms10.Window.8.app.0.abc"
	)
	cases := []struct {
		name           string
		title          string
		class          string
		procPath       string
		visible        bool
		expectedPython string
		want           int
	}{
		{"pythonw exact title visible", "班级作业板", winForms, runtimePython, true, runtimePython, 95},
		{"pythonw suffix title hidden", "高一(3)班 · 班级作业板", winForms, runtimePython, false, runtimePython, 90},
		{"python.exe exact title", "班级作业板", winForms, `C:\CHB\runtime\python.exe`, true, runtimePython, 95},
		{"pythonw dialog exact title visible", "班级作业板", "#32770", runtimePython, true, runtimePython, 90},
		{"pythonw non-WinForms exact title hidden", "班级作业板", "#32770", runtimePython, false, runtimePython, 85},
		{"browser exact title", "高二(1)班 · 班级作业板", "Chrome_WidgetWin_1", `C:\Edge\msedge.exe`, true, runtimePython, 0},
		{"browser Edge suffix", "高二(1)班 · 班级作业板 - Microsoft Edge", "Chrome_WidgetWin_1", `C:\Edge\msedge.exe`, true, runtimePython, 0},
		{"explorer exact title", "班级作业板", "CabinetWClass", `C:\Windows\explorer.exe`, true, runtimePython, 0},
		{"WinForms installer exact title", "班级作业板", winForms, `C:\CHB\tools\setup.exe`, true, runtimePython, 0},
		{"launcher dialog exact title", "班级作业板", "#32770", `C:\CHB\班级作业板.exe`, true, runtimePython, 0},
		{"off-runtime pythonw custom title", "别的应用", winForms, otherPython, true, runtimePython, 0},
		{"off-runtime pythonw app-like title", "班级作业板2", winForms, otherPython, true, runtimePython, 0},
		{"off-runtime pythonw empty title", "", winForms, otherPython, true, runtimePython, 0},
		{"runtime pythonw non-WinForms custom title", "自定义标题", "TkTopLevel", runtimePython, true, runtimePython, 0},
		{"runtime pythonw changed title fallback", "自定义页面标题", winForms, runtimePython, true, runtimePython, 75},
		{"runtime pythonw empty title fallback hidden", "", winForms, runtimePython, false, runtimePython, 70},
		{"runtime pythonw title contains app (fallback)", "班级作业板2", winForms, runtimePython, true, runtimePython, 75},
		{"runtime pythonw python.exe sibling fallback", "自定义", winForms, `C:\CHB\runtime\python.exe`, true, runtimePython, 75},
		{"restricted process WinForms exact title", "班级作业板", winForms, "", true, runtimePython, 95},
		{"restricted process unknown both exact title", "班级作业板", "", "", true, runtimePython, 55},
		{"restricted process no title WinForms", "", winForms, "", true, runtimePython, 0},
		{"runtime unknown pythonw WinForms empty title", "", winForms, runtimePython, true, "", 65},
		{"runtime unknown pythonw WinForms unrelated title", "别的应用", winForms, runtimePython, true, "", 0},
	}
	for _, tc := range cases {
		got := scoreFor(tc.title, tc.class, tc.procPath, tc.visible, tc.expectedPython)
		if got != tc.want {
			t.Errorf("%s: score = %d, want %d", tc.name, got, tc.want)
		}
	}

	// Own process id and the launcher executable are never candidates.
	selfWindow := windowInfo{
		hwnd:     0x200,
		title:    "班级作业板",
		class:    "WindowsForms10.Window.8.app.0.abc",
		pid:      999,
		procPath: runtimePython,
		procName: "pythonw.exe",
		visible:  true,
	}
	ctx := &matchContext{selfPID: 999, selfExe: `C:\CHB\班级作业板.exe`, expectedPython: runtimePython, appName: appTitle}
	if score := windowMatchScore(&selfWindow, ctx); score != 0 {
		t.Errorf("own pid scored %d, want 0", score)
	}
	selfWindow.pid = 1234
	selfWindow.procPath = `C:\CHB\班级作业板.exe`
	selfWindow.procName = `班级作业板.exe`
	if score := windowMatchScore(&selfWindow, ctx); score != 0 {
		t.Errorf("own executable scored %d, want 0", score)
	}

	// A Python #32770 dialog carrying the exact title still matches, but the
	// WinForms main window must outrank it so a modal dialog does not shadow
	// the app window (mode switching also skips #32770 explicitly).
	mainWindow := windowInfo{hwnd: 0x300, title: "班级作业板", class: winForms, pid: 1234, procPath: runtimePython, procName: "pythonw.exe", visible: true}
	dialogWindow := windowInfo{hwnd: 0x301, title: "班级作业板", class: "#32770", pid: 1234, procPath: runtimePython, procName: "pythonw.exe", visible: true}
	if mainScore, dialogScore := windowMatchScore(&mainWindow, ctx), windowMatchScore(&dialogWindow, ctx); mainScore <= dialogScore {
		t.Errorf("WinForms main score %d must beat #32770 dialog score %d", mainScore, dialogScore)
	}
}

func TestRaiseWindowToTopRoundTrip(t *testing.T) {
	hwnd := createTestWindow(t, "CHBTestRaiseWindow", "raise-test", 0, testWsOverlappedWindow)
	showWindow(hwnd, testSwShowNormal)

	ok, method := raiseWindowToTop(hwnd)
	if !ok || method != "topmost-roundtrip" {
		t.Fatalf("raiseWindowToTop(normal) = (%v, %q), want (true, topmost-roundtrip)", ok, method)
	}
	if windowExStyle(hwnd)&wsExTopmost != 0 {
		t.Error("normal window was left permanently topmost after round-trip")
	}
}

func TestRaiseWindowToTopKeepsExistingTopmost(t *testing.T) {
	hwnd := createTestWindow(t, "CHBTestTopmostWindow", "topmost-test", wsExTopmost, testWsOverlappedWindow|testWsVisible)
	showWindow(hwnd, testSwShowNormal)

	ok, method := raiseWindowToTop(hwnd)
	if !ok || method != "already-topmost" {
		t.Fatalf("raiseWindowToTop(topmost) = (%v, %q), want (true, already-topmost)", ok, method)
	}
	if windowExStyle(hwnd)&wsExTopmost == 0 {
		t.Error("existing topmost state was cleared")
	}
}

func TestActivateWindowShowsHiddenWindow(t *testing.T) {
	hwnd := createTestWindow(t, "CHBTestHiddenWindow", "高一(3)班 · 班级作业板", 0, testWsOverlappedWindow)
	if isWindowVisible(hwnd) {
		t.Fatal("test window unexpectedly visible before activation")
	}
	result := activateWindow(windowInfo{hwnd: hwnd, title: "高一(3)班 · 班级作业板"})
	if !result.success {
		t.Fatalf("activateWindow(hidden) failed: %+v", result)
	}
	if !isWindowVisible(hwnd) {
		t.Error("hidden window is still not visible after activation")
	}
}

func TestActivateWindowRestoresMinimizedWindow(t *testing.T) {
	hwnd := createTestWindow(t, "CHBTestMinimizedWindow", "高一(3)班 · 班级作业板", 0, testWsOverlappedWindow)
	showWindow(hwnd, testSwShowMinimized)
	if !isIconic(hwnd) {
		t.Fatal("test window not minimized before activation")
	}
	result := activateWindow(windowInfo{hwnd: hwnd, title: "高一(3)班 · 班级作业板"})
	if !result.success {
		t.Fatalf("activateWindow(minimized) failed: %+v", result)
	}
	if result.stillMinimized || isIconic(hwnd) {
		t.Error("minimized window was not restored")
	}
}

func TestActivateWindowKeepsMaximizedState(t *testing.T) {
	hwnd := createTestWindow(t, "CHBTestMaximizedWindow", "高一(3)班 · 班级作业板", 0, testWsOverlappedWindow)
	showWindow(hwnd, testSwShowMaximized)
	zoomed, _, _ := testProcIsZoomed.Call(hwnd)
	if zoomed == 0 {
		t.Fatal("test window not maximized before activation")
	}
	result := activateWindow(windowInfo{hwnd: hwnd, title: "高一(3)班 · 班级作业板"})
	if !result.success {
		t.Fatalf("activateWindow(maximized) failed: %+v", result)
	}
	zoomed, _, _ = testProcIsZoomed.Call(hwnd)
	if zoomed == 0 {
		t.Error("maximized window lost its maximized state")
	}
}

// ---------------------------------------------------------------------------
// v1.5.1 display-mode switch (--classic / --desktop)
// ---------------------------------------------------------------------------
func TestRequestedModeFromArgs(t *testing.T) {
	cases := []struct {
		args []string
		want string
	}{
		{nil, ""},
		{[]string{"--port", "5080"}, ""},
		{[]string{"--classic"}, "classic"},
		{[]string{"--desktop"}, "desktop"},
		{[]string{"--classic", "--port", "5233", "--data-dir", `Z:\tmp\data`}, "classic"},
		{[]string{"--port", "5233", "--desktop"}, "desktop"},
		{[]string{"--desktop", "--classic"}, "classic"}, // app.py gives --classic precedence
		{[]string{"--classic-mode"}, ""},                // only exact flags count
		{[]string{"--browser", "--classic"}, "classic"},
	}
	for _, tc := range cases {
		if got := requestedModeFromArgs(tc.args); got != tc.want {
			t.Errorf("requestedModeFromArgs(%q) = %q, want %q", tc.args, got, tc.want)
		}
	}
}

func TestIsDialogWindowClass(t *testing.T) {
	if !isDialogWindowClass("#32770") || !isDialogWindowClass(" #32770 ") {
		t.Error("#32770 must be treated as a dialog class")
	}
	for _, class := range []string{"", "WindowsForms10.Window.8.app.0.abc", "#32770x", "Chrome_WidgetWin_1"} {
		if isDialogWindowClass(class) {
			t.Errorf("isDialogWindowClass(%q) = true, want false", class)
		}
	}
}

func TestClassifyWindowModeValues(t *testing.T) {
	const (
		framed      = wsCaption | wsThickFrame
		frameless   = wsPopup | wsSysMenu | wsMinimizeBox
		captionOnly = wsCaption | wsSysMenu
		thickOnly   = wsThickFrame | wsSysMenu
	)
	cases := []struct {
		name         string
		style        uintptr
		exStyle      uintptr
		zoomed       bool
		width        int32
		monitorWidth int32
		wantMode     string
		wantReason   string
	}{
		{"framed classic", framed, 0x100, false, 1200, 1920, "classic", "framed"},
		{"framed classic maximized", framed, 0x100, true, 1920, 1920, "classic", "framed"},
		{"framed plus toolwindow", framed, wsExToolWindow, false, 900, 1920, "unknown", "partial-frame-or-toolwindow"},
		{"caption only", captionOnly, 0, false, 900, 1920, "unknown", "partial-frame-or-toolwindow"},
		{"thickframe only", thickOnly, 0, false, 900, 1920, "unknown", "partial-frame-or-toolwindow"},
		{"frameless toolwindow note", frameless, wsExToolWindow, false, 800, 1920, "desktop", "frameless-toolwindow"},
		{"frameless toolwindow wide (DPI/narrow screen)", frameless, wsExToolWindow, false, 1000, 1920, "desktop", "frameless-toolwindow"},
		{"frameless half-width note", frameless, wsExAppWindow, false, 800, 1920, "desktop", "frameless-half-width"},
		{"frameless wide non-toolwindow", frameless, wsExAppWindow, false, 1200, 1920, "unknown", "wide-frameless"},
		{"borderless maximized (classic fullscreen)", frameless, 0, true, 1920, 1920, "unknown", "borderless-maximized"},
		{"frameless toolwindow no geometry", frameless, wsExToolWindow, false, 0, 1920, "unknown", "toolwindow-invalid-geometry"},
		{"frameless no geometry", frameless, 0, false, 0, 0, "unknown", "wide-frameless"},
	}
	for _, tc := range cases {
		mode, reason := classifyWindowModeValues(tc.style, tc.exStyle, tc.zoomed, tc.width, tc.monitorWidth)
		if mode != tc.wantMode || reason != tc.wantReason {
			t.Errorf("%s: got (%q, %q), want (%q, %q)", tc.name, mode, reason, tc.wantMode, tc.wantReason)
		}
	}
}

func TestClassifyWindowModeRealWindows(t *testing.T) {
	framed := createTestWindow(t, "CHBTestModeFramed", "framed", 0, testWsOverlappedWindow)
	showWindow(framed, testSwShowNormal)
	if mode, detail := classifyWindowMode(framed); mode != "classic" {
		t.Errorf("framed window classified %q (%s), want classic", mode, detail)
	}

	framelessNote := createTestWindow(t, "CHBTestModeNote", "note", wsExToolWindow, wsPopup|wsSysMenu|wsMinimizeBox|testWsVisible)
	showWindow(framelessNote, testSwShowNormal)
	if mode, detail := classifyWindowMode(framelessNote); mode != "desktop" {
		t.Errorf("frameless toolwindow classified %q (%s), want desktop", mode, detail)
	}

	framelessSmall := createTestWindow(t, "CHBTestModeSmall", "small", 0, wsPopup|wsSysMenu|wsMinimizeBox|testWsVisible)
	showWindow(framelessSmall, testSwShowNormal)
	if mode, detail := classifyWindowMode(framelessSmall); mode != "desktop" {
		t.Errorf("small frameless window classified %q (%s), want desktop", mode, detail)
	}

	fullscreen := createTestWindow(t, "CHBTestModeFullscreen", "fullscreen", 0, wsPopup|wsSysMenu|wsMinimizeBox)
	showWindow(fullscreen, testSwShowMaximized)
	if mode, detail := classifyWindowMode(fullscreen); mode != "unknown" {
		t.Errorf("borderless maximized window classified %q (%s), want unknown", mode, detail)
	}
}

// startPumpedWindow creates a window on its own locked thread with a real
// message loop, so a posted WM_CLOSE is dispatched (like the separate app
// process does).  The goroutine exits when the window is destroyed.
func startPumpedWindow(t *testing.T, className, title string, style uintptr) uintptr {
	t.Helper()
	hwndCh := make(chan uintptr, 1)
	readyCh := make(chan struct{})
	go func() {
		runtime.LockOSThread()
		defer runtime.UnlockOSThread()
		hInstance, _, _ := testProcGetModuleHandleW.Call(0)
		classPtr, _ := syscall.UTF16PtrFromString(className)
		if !testWindowClasses[className] {
			var wc testWndClassExW
			wc.cbSize = uint32(unsafe.Sizeof(wc))
			wc.style = 0x0003
			wc.lpfnWndProc = syscall.NewCallback(testWndProc)
			wc.hInstance = hInstance
			wc.hbrBackground = 6
			wc.lpszClassName = classPtr
			atom, _, _ := testProcRegisterClassExW.Call(uintptr(unsafe.Pointer(&wc)))
			if atom != 0 {
				testWindowClasses[className] = true
			}
		}
		titlePtr, _ := syscall.UTF16PtrFromString(title)
		hwnd, _, _ := testProcCreateWindowExW.Call(
			0,
			uintptr(unsafe.Pointer(classPtr)),
			uintptr(unsafe.Pointer(titlePtr)),
			style,
			120, 120, 480, 320,
			0, 0, hInstance, 0,
		)
		hwndCh <- hwnd
		if hwnd == 0 {
			close(readyCh)
			return
		}
		showWindow(hwnd, testSwShowNormal)
		close(readyCh)
		var m testMsg
		for {
			ret, _, _ := testProcGetMessageW.Call(uintptr(unsafe.Pointer(&m)), 0, 0, 0)
			if int32(ret) <= 0 {
				break
			}
			testProcTranslateMessage.Call(uintptr(unsafe.Pointer(&m)))
			testProcDispatchMessageW.Call(uintptr(unsafe.Pointer(&m)))
		}
	}()
	hwnd := <-hwndCh
	<-readyCh
	if hwnd == 0 {
		t.Fatal("startPumpedWindow: CreateWindowExW failed")
	}
	t.Cleanup(func() {
		if isWindow(hwnd) {
			postCloseMessage(hwnd)
			deadline := time.Now().Add(2 * time.Second)
			for isWindow(hwnd) && time.Now().Before(deadline) {
				time.Sleep(10 * time.Millisecond)
			}
		}
	})
	return hwnd
}

func TestPerformModeSwitchPostsCloseAndWaits(t *testing.T) {
	hwnd := startPumpedWindow(t, "CHBTestModeSwitch", "classic window", testWsOverlappedWindow)
	// pid 0 keeps the process-exit check trivially true in-process; the
	// window still has to disappear (via the posted WM_CLOSE) before
	// performModeSwitch reports closed.
	outcome := performModeSwitch(windowInfo{hwnd: hwnd, title: "班级作业板", pid: 0}, "desktop", "classic", "test")
	if outcome.status != "closed" {
		t.Fatalf("performModeSwitch status = %q, want closed", outcome.status)
	}
	if !outcome.windowGone || !outcome.processGone {
		t.Errorf("outcome windowGone=%v processGone=%v, want true/true", outcome.windowGone, outcome.processGone)
	}
	if isWindow(hwnd) {
		t.Error("WM_CLOSE did not close the existing window")
	}
}

func TestWaitForWindowAndProcessClosedTimeout(t *testing.T) {
	// Invalid hwnd is already "gone", but our own live pid is not: the wait
	// must time out instead of claiming the old instance exited.
	windowGone, processGone, elapsed, timedOut := waitForWindowAndProcessClosed(0xDEAD, uint32(os.Getpid()), 200*time.Millisecond)
	if !timedOut || !windowGone || processGone {
		t.Fatalf("wait = (gone=%v pidGone=%v timedOut=%v elapsed=%s), want (true, false, true, ~200ms)", windowGone, processGone, timedOut, elapsed)
	}
	if elapsed < 150*time.Millisecond {
		t.Errorf("wait returned too early: %s", elapsed)
	}

	// With no usable pid, a missing window is immediately considered closed.
	windowGone, processGone, _, timedOut = waitForWindowAndProcessClosed(0xDEAD, 0, time.Second)
	if timedOut || !windowGone || !processGone {
		t.Errorf("wait(pid=0) = (gone=%v pidGone=%v timedOut=%v), want true/true/false", windowGone, processGone, timedOut)
	}
}

func TestFindDialogWindowForProcess(t *testing.T) {
	mainHwnd := startPumpedWindow(t, "CHBTestDialogMain", "班级作业板", testWsOverlappedWindow)
	dialogHwnd := startPumpedWindow(t, "#32770", "退出班级作业板？", testWsOverlappedWindow)
	if found, ok := findDialogWindowForProcess(uint32(os.Getpid())); !ok || found != dialogHwnd {
		t.Errorf("findDialogWindowForProcess = (0x%X, %v), want (0x%X, true)", found, ok, dialogHwnd)
	}
	// A process without a #32770 dialog reports none; closing the dialog via
	// WM_CLOSE removes it from the enumeration.
	postCloseMessage(dialogHwnd)
	deadline := time.Now().Add(2 * time.Second)
	for isWindow(dialogHwnd) && time.Now().Before(deadline) {
		time.Sleep(10 * time.Millisecond)
	}
	if found, ok := findDialogWindowForProcess(uint32(os.Getpid())); ok {
		t.Errorf("dialog still detected after close: hwnd=0x%X (main=0x%X)", found, mainHwnd)
	}
}

func TestProcessIsAlive(t *testing.T) {
	if !processIsAlive(uint32(os.Getpid())) {
		t.Error("own process should be reported alive")
	}
	if processIsAlive(0) {
		t.Error("pid 0 must not be reported alive")
	}
	if processIsAlive(0x7FFFFFF0) {
		t.Error("nonexistent pid must not be reported alive")
	}
}
