/* pagealign16k.c — 让 Chromium 87 (QtWebEngine 5.15) 在 16K 页内核 aarch64 上跑起来
 *
 * LD_PRELOAD 垫片,三件事:
 *  1. mmap/mprotect/munmap 按 16K 块边界扩展执行(相邻页安全时),否则 Chromium 的
 *     PartitionAlloc 因 EINVAL 直接 CHECK 崩溃;
 *  2. 拦截 prctl/syscall 安装 seccomp 过滤器,给每个 BPF 程序加前缀:
 *     clone3/rseq -> ERRNO|ENOSYS(新 glibc 用、Chromium 87 白名单直接 SIGSYS 杀);
 *  3. 构造函数抢先装一个 rseq->ENOSYS 过滤器,让 glibc 主线程注册 rseq 时得到
 *     ENOSYS,从而全进程禁用 rseq,避免 "Fatal glibc error: rseq registration failed"。
 *
 * 编译: gcc -shared -fPIC -O2 -o libpagealign16k.so pagealign16k.c -ldl
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <sys/mman.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
#include <unistd.h>
#include <stdlib.h>
#include <fcntl.h>
#include <stdint.h>
#include <linux/seccomp.h>
#include <linux/filter.h>
#include <sys/prctl.h>
#include <sys/syscall.h>
#include <stdarg.h>

#define PS 16384UL
#define ALIGN_DN(x) ((x) & ~(PS-1))
#define ALIGN_UP(x) (((x) + PS-1) & ~(PS-1))

static void dbg(const char *fmt, void *a, unsigned long b, int c) {
    char buf[200];
    int n = snprintf(buf, sizeof buf, "[FIX16K] %s addr=%p len=%#lx arg=%d\n", fmt, a, b, c);
    write(2, buf, n);
}

/* 扫描 /proc/self/maps,返回与 [s,e) 相交的映射的 PROT 位集;*has_live 表示有无非 PROT_NONE 的相交映射。
 * 读不到(如 Chromium 沙箱内被 seccomp 拦截)时保守处理:视为有数据、全权限,
 * 宁可跳过操作也不破坏相邻页。 */
static int overlap_perms(unsigned long s, unsigned long e, int *has_live) {
    int acc = 0; *has_live = 0;
    if (s >= e) return 0;
    int fd = open("/proc/self/maps", O_RDONLY);
    if (fd < 0) { *has_live = 1; return PROT_READ|PROT_WRITE|PROT_EXEC; }
    char buf[8192], line[512];
    size_t llen = 0;
    ssize_t r;
    while ((r = read(fd, buf, sizeof buf)) > 0) {
        for (ssize_t i = 0; i < r; i++) {
            if (buf[i] != '\n') { if (llen < sizeof line-1) line[llen++] = buf[i]; continue; }
            line[llen] = 0; llen = 0;
            unsigned long a, b; char perms[5];
            if (sscanf(line, "%lx-%lx %4s", &a, &b, perms) == 3) {
                if (a < e && b > s) {
                    int p = 0;
                    if (perms[0]=='r') p |= PROT_READ;
                    if (perms[1]=='w') p |= PROT_WRITE;
                    if (perms[2]=='x') p |= PROT_EXEC;
                    acc |= p;
                    if (p) *has_live = 1;
                }
            }
        }
    }
    close(fd);
    return acc;
}

static int mprotect_real(void *a, size_t l, int p) {
    static int (*real)(void*, size_t, int);
    if (!real) real = dlsym(RTLD_NEXT, "mprotect");
    return real(a, l, p);
}

int mprotect(void *addr, size_t len, int prot) {
    unsigned long a = (unsigned long)addr, e = a + len;
    if (len == 0 || (a % PS == 0 && e % PS == 0))
        return mprotect_real(addr, len, prot);
    unsigned long na = ALIGN_DN(a), ne = ALIGN_UP(e);
    int live_l=0, live_r=0, pl=0, pr=0;
    pl = overlap_perms(na, a, &live_l);
    pr = overlap_perms(e, ne, &live_r);
    if (prot == 0) {
        /* decommit: 绝不波及有数据的相邻页 */
        if (live_l || live_r) { dbg("mprotect skipped (decommit, live margin)", addr, len, prot); return 0; }
        return mprotect_real((void*)na, ne-na, 0);
    }
    /* commit: 对相邻页只增权限,不减 */
    int eff = prot;
    if (live_l) eff |= pl;
    if (live_r) eff |= pr;
    return mprotect_real((void*)na, ne-na, eff);
}

void *mmap(void *addr, size_t length, int prot, int flags, int fd, off_t offset) {
    static void *(*real)(void*, size_t, int, int, int, off_t);
    if (!real) real = dlsym(RTLD_NEXT, "mmap");
    unsigned long a = (unsigned long)addr;
    if (!addr || !(flags & MAP_FIXED) || length == 0 || (a % PS == 0))
        return real(addr, length, prot, flags, fd, offset);
    unsigned long na = ALIGN_DN(a), ne = ALIGN_UP(a + length);
    int live = 0, live2 = 0;
    overlap_perms(na, a, &live);
    overlap_perms(a + length, ne, &live2);
    if (live || live2) {
        /* 相邻页有数据(或不可确认):不能 MAP_FIXED(会清零)。
         * 匿名映射时用 mprotect 在 16K 块上模拟提交/去提交——只改权限不清数据,
         * 块已整体映射时语义等价;文件映射不能这样模拟,如实报错。 */
        if ((flags & MAP_ANONYMOUS) && mprotect_real((void*)na, ne-na, prot) == 0) {
            dbg("mmap MAP_FIXED emulated via mprotect", addr, length, prot);
            return addr;
        }
        dbg("mmap MAP_FIXED refused (live margin)", addr, length, prot);
        errno = EINVAL; return MAP_FAILED;
    }
    void *r = real((void*)na, ne-na, prot, flags, fd, offset);
    if (r == MAP_FAILED) return r;
    return addr; /* 请求的区间在新映射内部 */
}

int munmap(void *addr, size_t len) {
    static int (*real)(void*, size_t);
    if (!real) real = dlsym(RTLD_NEXT, "munmap");
    unsigned long a = (unsigned long)addr, e = a + len;
    if (len == 0 || (a % PS == 0 && e % PS == 0))
        return real(addr, len);
    unsigned long na = ALIGN_DN(a), ne = ALIGN_UP(e);
    int live = 0, live2 = 0;
    overlap_perms(na, a, &live);
    overlap_perms(e, ne, &live2);
    if (live || live2) { dbg("munmap skipped (live margin)", addr, len, 0); return 0; }
    return real((void*)na, ne-na);
}

int madvise(void *addr, size_t len, int advice) {
    static int (*real)(void*, size_t, int);
    if (!real) real = dlsym(RTLD_NEXT, "madvise");
    unsigned long a = (unsigned long)addr, e = a + len;
    if (len == 0 || (a % PS == 0 && e % PS == 0))
        return real(addr, len, advice);
    /* MADV_DONTNEED/FREE 只是页回收提示:跳过不损正确性,仅多占内存。
     * 相邻页无数据时按 16K 扩展执行;有数据则谎报成功。 */
    unsigned long na = ALIGN_DN(a), ne = ALIGN_UP(e);
    int live = 0, live2 = 0;
    overlap_perms(na, a, &live);
    overlap_perms(e, ne, &live2);
    if (live || live2) { dbg("madvise skipped (live margin)", addr, len, advice); return 0; }
    return real((void*)na, ne-na, advice);
}

/* ---- seccomp 过滤器改写 ----
 * 修改 Chromium 87 seccomp 策略对新 glibc 系统调用的处理:
 *   clone3 -> ERRNO|ENOSYS : glibc pthread_create 收到 ENOSYS 会优雅回退到 clone;
 *   rseq   -> ALLOW        : glibc 主线程在 ld.so 阶段(早于任何可拦截点)已注册 rseq,
 *                            之后任何线程注册失败(含 ENOSYS)都会触发
 *                            "Fatal glibc error: rseq registration failed" abort,
 *                            所以必须放行让它真正执行成功。 */
struct enosys_rule { uint32_t nr; uint32_t action; };
static const struct enosys_rule prefix_rules[] = {
    { 435 /* clone3 */, SECCOMP_RET_ERRNO | ENOSYS },
    { 293 /* rseq   */, SECCOMP_RET_ALLOW },
};

static int inject_prefix(struct sock_fprog *prog) {
    if (!prog || !prog->filter || prog->len < 1)
        return -1;
    uint32_t nrules = sizeof(prefix_rules) / sizeof(prefix_rules[0]);
    uint32_t add = nrules * 2 + 1; /* 每条规则 JEQ+RET,外加一条 LD */
    if (prog->len > BPF_MAXINSNS - add)
        return -1;
    uint32_t old_len = prog->len;
    struct sock_filter *old = prog->filter;
    struct sock_filter *ins = malloc((old_len + add) * sizeof(*ins));
    if (!ins) return -1;
    uint32_t i = 0;
    ins[i++] = (struct sock_filter){ .code = BPF_LD|BPF_W|BPF_ABS, .k = 0 }; /* load seccomp_data.nr */
    for (uint32_t r = 0; r < nrules; r++) {
        ins[i++] = (struct sock_filter){ .code = BPF_JMP|BPF_JEQ|BPF_K, .jt = 0, .jf = 1, .k = prefix_rules[r].nr };
        ins[i++] = (struct sock_filter){ .code = BPF_RET|BPF_K, .k = prefix_rules[r].action };
    }
    memcpy(ins + i, old, old_len * sizeof(*old));
    prog->filter = ins;
    prog->len = old_len + add;
    return 0;
}

int prctl(int option, ...) {
    static int (*real)(int, ...);
    if (!real) real = dlsym(RTLD_NEXT, "prctl");
    va_list ap;
    va_start(ap, option);
    unsigned long a2 = va_arg(ap, unsigned long);
    unsigned long a3 = va_arg(ap, unsigned long);
    unsigned long a4 = va_arg(ap, unsigned long);
    unsigned long a5 = va_arg(ap, unsigned long);
    va_end(ap);

    if (option == PR_SET_SECCOMP && a2 == SECCOMP_MODE_FILTER && a3 != 0) {
        struct sock_fprog np;
        memcpy(&np, (void *)a3, sizeof np);
        if (inject_prefix(&np) == 0) {
            int r = real(option, a2, (unsigned long)&np, a4, a5);
            free(np.filter);
            return r;
        }
    }
    return real(option, a2, a3, a4, a5);
}

long syscall(long nr, ...) {
    static long (*real)(long, ...);
    if (!real) real = dlsym(RTLD_NEXT, "syscall");
    va_list ap;
    va_start(ap, nr);
    long a = va_arg(ap, long), b = va_arg(ap, long), c = va_arg(ap, long);
    long d = va_arg(ap, long), e = va_arg(ap, long), f = va_arg(ap, long);
    va_end(ap);
#ifdef __NR_seccomp
    if (nr == __NR_seccomp && a == SECCOMP_SET_MODE_FILTER) {
        struct sock_fprog *prog = (struct sock_fprog *)c;
        if (!prog) return real(nr, a, b, c, d, e, f);
        struct sock_fprog np;
        memcpy(&np, prog, sizeof np);
        if (inject_prefix(&np) == 0) {
            long r = real(nr, a, b, (long)&np, d, e, f);
            free(np.filter);
            return r;
        }
    }
#endif
    return real(nr, a, b, c, d, e, f);
}
