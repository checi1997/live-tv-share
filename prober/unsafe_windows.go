//go:build windows

package main

import "unsafe"

func unsafePtr(p *uint16) uintptr { return uintptr(unsafe.Pointer(p)) }
