//go:build windows

package main

import "syscall"

// 让 Windows 控制台按 UTF-8 显示中文，避免乱码
func init() {
	k := syscall.NewLazyDLL("kernel32.dll")
	_, _, _ = k.NewProc("SetConsoleOutputCP").Call(65001)
	title, err := syscall.UTF16PtrFromString("直播源本地探测工具")
	if err == nil {
		_, _, _ = k.NewProc("SetConsoleTitleW").Call(uintptr(unsafePtr(title)))
	}
}
