#ifndef PROC_GUARD_TEST_CORE_READ_H
#define PROC_GUARD_TEST_CORE_READ_H
#define BPF_CORE_READ(source, field) ((source)->field)
#define BPF_CORE_READ_INTO(destination, source, field) \
    bpf_core_read(destination, sizeof(*(destination)), &(source)->field)

extern void *test_failed_read;

static inline int bpf_core_read(void *destination, unsigned int size, void *source)
{
    if (source == test_failed_read) {
        memset(destination, 0, size);
        return -1;
    }
    memcpy(destination, source, size);
    return 0;
}
#endif
