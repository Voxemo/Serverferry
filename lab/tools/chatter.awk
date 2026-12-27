# Log output of a busy service: 4000 lines at once (dated over the last hours), then one a second.
function pick(list,    parts) { return parts[int(rand() * split(list, parts, "|")) + 1] }
function hex(length_,    text) {
    while (length(text) < length_) text = text substr("0123456789abcdef", int(rand() * 16) + 1, 1)
    return text
}
function emit(at,    level, chance, text, ms, id) {
    chance = rand(); ms = int(rand() * rand() * 900) + 3; id = "req-" hex(8); count++
    level = chance < 0.02 ? "ERROR" : chance < 0.08 ? "WARN" : chance < 0.3 ? "DEBUG" : "INFO"
    if (level == "ERROR") {
        text = pick("job failed: connection to db.internal.lab.test:5432 refused|job failed: upstream returned 502|job failed: payload <invoice total=\"12.50\"> is not valid JSON")
        ms = 5000
    } else if (level == "WARN") text = pick("slow query|retrying, attempt 2 of 5|queue is 80% full")
    else if (level == "DEBUG") text = pick("cache hit|cache miss|lock acquired|lock released")
    else text = pick("job finished|job started|email queued for Zoë Müller|invoice rendered|report exported")
    printf "%s %s%-5s\033[0m service=%s version=%s seq=%d request_id=%s queue=%s duration_ms=%d msg=\"%s\"\n", \
        strftime("%Y-%m-%dT%H:%M:%SZ", at, 1), colour[level], level, service, version, count, id, \
        pick("default|mail|reports"), ms, text
    if (level == "ERROR" && rand() < 0.3)
        printf "Traceback (most recent call last):\n  File \"/app/jobs.py\", line %d, in run\n    self.handle(job)\nJobError: %s\n", int(rand() * 300) + 1, id
}
BEGIN {
    srand(now)
    colour["ERROR"] = "\033[31m"; colour["WARN"] = "\033[33m"; colour["INFO"] = "\033[32m"; colour["DEBUG"] = "\033[90m"
    for (i = 4000; i > 0; i--) emit(now - i * 3)
    fflush()
    while (1) { system("sleep 1"); emit(systime()); fflush() }
}
