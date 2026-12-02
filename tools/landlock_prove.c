/*
 * Wave48 — minimal Linux Landlock prove binary (ABI v1 filesystem restrict).
 * Self-contained: does not require linux/landlock.h on the build host.
 *
 * Build (Linux/WSL):  cc -O2 -o tools/landlock_prove tools/landlock_prove.c
 * Run:                ./tools/landlock_prove /tmp/allow /etc/passwd
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/syscall.h>
#include <unistd.h>

#ifndef __NR_landlock_create_ruleset
#define __NR_landlock_create_ruleset 444
#endif
#ifndef __NR_landlock_add_rule
#define __NR_landlock_add_rule 445
#endif
#ifndef __NR_landlock_restrict_self
#define __NR_landlock_restrict_self 446
#endif

/* ABI v1 bit layout (must match uapi linux/landlock.h). Wave106: prior
 * READ_FILE=(1<<0) was actually EXECUTE, so deny_after stayed 0. */
#ifndef LANDLOCK_ACCESS_FS_EXECUTE
#define LANDLOCK_ACCESS_FS_EXECUTE (1ULL << 0)
#endif
#ifndef LANDLOCK_ACCESS_FS_WRITE_FILE
#define LANDLOCK_ACCESS_FS_WRITE_FILE (1ULL << 1)
#endif
#ifndef LANDLOCK_ACCESS_FS_READ_FILE
#define LANDLOCK_ACCESS_FS_READ_FILE (1ULL << 2)
#endif
#ifndef LANDLOCK_ACCESS_FS_READ_DIR
#define LANDLOCK_ACCESS_FS_READ_DIR (1ULL << 3)
#endif
#ifndef LANDLOCK_RULE_PATH_BENEATH
#define LANDLOCK_RULE_PATH_BENEATH 1
#endif

struct landlock_ruleset_attr {
  uint64_t handled_access_fs;
};
struct landlock_path_beneath_attr {
  uint64_t allowed_access;
  int32_t parent_fd;
};

static int ll_create(struct landlock_ruleset_attr *attr, size_t size, uint32_t flags) {
  return (int)syscall(__NR_landlock_create_ruleset, attr, size, flags);
}
static int ll_add(int fd, int type, const void *attr, uint32_t flags) {
  return (int)syscall(__NR_landlock_add_rule, fd, type, attr, flags);
}
static int ll_restrict(int fd, uint32_t flags) {
  return (int)syscall(__NR_landlock_restrict_self, fd, flags);
}

static int try_open(const char *path) {
  int fd = open(path, O_RDONLY | O_CLOEXEC);
  if (fd < 0) return -errno;
  close(fd);
  return 0;
}

int main(int argc, char **argv) {
  const char *allow_dir = argc > 1 ? argv[1] : "/tmp";
  const char *deny_path = argc > 2 ? argv[2] : "/etc/passwd";
  int allow_before = try_open(allow_dir);
  int deny_before = try_open(deny_path);

  struct landlock_ruleset_attr rs;
  memset(&rs, 0, sizeof(rs));
  rs.handled_access_fs = LANDLOCK_ACCESS_FS_READ_FILE | LANDLOCK_ACCESS_FS_READ_DIR;
  int ruleset = ll_create(&rs, sizeof(rs), 0);
  if (ruleset < 0) {
    printf("{\"ok\":false,\"landlock_linux_done\":false,\"error\":\"create_ruleset errno=%d\",\"abi\":\"v1\"}\n",
           errno);
    return 2;
  }

  int dirfd = open(allow_dir, O_PATH | O_CLOEXEC);
  if (dirfd < 0) {
    printf("{\"ok\":false,\"landlock_linux_done\":false,\"error\":\"open allow_dir errno=%d\"}\n", errno);
    close(ruleset);
    return 3;
  }
  struct landlock_path_beneath_attr path_beneath;
  memset(&path_beneath, 0, sizeof(path_beneath));
  path_beneath.allowed_access = LANDLOCK_ACCESS_FS_READ_FILE | LANDLOCK_ACCESS_FS_READ_DIR;
  path_beneath.parent_fd = dirfd;
  if (ll_add(ruleset, LANDLOCK_RULE_PATH_BENEATH, &path_beneath, 0) < 0) {
    printf("{\"ok\":false,\"landlock_linux_done\":false,\"error\":\"add_rule errno=%d\"}\n", errno);
    close(dirfd);
    close(ruleset);
    return 4;
  }
  close(dirfd);

  if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) < 0) {
    printf("{\"ok\":false,\"landlock_linux_done\":false,\"error\":\"no_new_privs errno=%d\"}\n", errno);
    close(ruleset);
    return 5;
  }
  if (ll_restrict(ruleset, 0) < 0) {
    printf("{\"ok\":false,\"landlock_linux_done\":false,\"error\":\"restrict_self errno=%d\"}\n", errno);
    close(ruleset);
    return 6;
  }
  close(ruleset);

  int allow_after = try_open(allow_dir);
  int deny_after = try_open(deny_path);
  int proved = (allow_after == 0) && (deny_after == -EACCES || deny_after == -EPERM);
  printf(
      "{\"ok\":%s,\"landlock_linux_done\":%s,\"abi\":\"v1\","
      "\"allow_dir\":\"%s\",\"deny_path\":\"%s\","
      "\"allow_before\":%d,\"deny_before\":%d,\"allow_after\":%d,\"deny_after\":%d,"
      "\"proved\":%s}\n",
      proved ? "true" : "false", proved ? "true" : "false", allow_dir, deny_path, allow_before,
      deny_before, allow_after, deny_after, proved ? "true" : "false");
  return proved ? 0 : 7;
}
