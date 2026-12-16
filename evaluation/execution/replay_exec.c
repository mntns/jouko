#define _GNU_SOURCE
#include <errno.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/resource.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

/* Fork from this small native process, never the Python supervisor. Linux
 * child high-water accounting can otherwise include pre-exec Python RSS.
 * The helper's inherited lifetime high-water is deliberately NOT measured. */
static double monotonic(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec / 1e9;
}

int main(int argc, char **argv) {
    if (argc < 4) return 125;
    pid_t child = fork();
    if (child < 0) return 125;
    if (!child) {
        if (setsid() < 0) _exit(126);
        execv(argv[3], argv + 3);
        perror("solver exec");
        _exit(127);
    }
    FILE *pidfile = fopen(argv[2], "w");
    if (!pidfile) { kill(child, SIGKILL); waitpid(child, NULL, 0); return 125; }
    fprintf(pidfile, "%ld\n", (long)child);
    fclose(pidfile);
    struct rusage usage;
    int status;
    pid_t reaped;
    do { reaped = wait4(child, &status, 0, &usage); } while (reaped < 0 && errno == EINTR);
    double end = monotonic();
    if (reaped < 0) return 125;
    FILE *result = fopen(argv[1], "w");
    if (!result) return 125;
    fprintf(result, "{\"status\":%d,\"end\":%.9f,\"maxrss_kib\":%ld,"
            "\"user_cpu_seconds\":%.9f,\"system_cpu_seconds\":%.9f}\n",
            status, end, usage.ru_maxrss,
            usage.ru_utime.tv_sec + usage.ru_utime.tv_usec / 1e6,
            usage.ru_stime.tv_sec + usage.ru_stime.tv_usec / 1e6);
    fclose(result);
    return 0;
}
