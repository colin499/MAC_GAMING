CC = x86_64-w64-mingw32-gcc
version.dll: version.c version.def
	$(CC) -O2 -shared -o $@ version.c version.def -nostartfiles -e DllMain -lkernel32 -lntdll -lmsvcrt -Wl,--enable-stdcall-fixup
