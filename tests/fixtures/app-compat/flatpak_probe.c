#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

int main(void) {
    const char *home = getenv("HOME");
    char sentinel[512];
    if (!home) return 1;
    int n = snprintf(sentinel, sizeof sentinel, "%s/myos-compat-private", home);
    if (n < 0 || (size_t)n >= sizeof sentinel) return 1;
    if (access("/.flatpak-info", R_OK) != 0 ||
        access("/usr/share/myos-compat/runtime-id", R_OK) != 0 ||
        access(sentinel, F_OK) == 0) return 1;
    puts("MYOS_FLATPAK_SANDBOX_OK");
    return 0;
}
