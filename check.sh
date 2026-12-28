#!/bin/bash

# ==========================================
# LINUX SERVER HEALTH CHECK
# Author: Shipra Sodhou
# Description: Monitors essential Linux
# server resources and system health.
# ==========================================

#Display header
print_header() {
    echo ""
    echo "=========================================="
    echo "       LINUX SERVER HEALTH CHECK"
    echo "=========================================="
    echo "Hostname: $(hostname)"
    echo "Date: $(date)"
}

#CPU Usage
check_cpu() {
    echo ""
    echo "---------- CPU USAGE ----------"

    CPU_USAGE=$(top -bn1 | awk -F'[:, ]+' '/Cpu\(s\)/ {
        for (i=1; i<=NF; i++) {
            if ($i == "id") {
                print 100 - $(i-1)
                exit
            }
        }
    }')

    echo "CPU Usage: ${CPU_USAGE:-Unavailable}%"
}

#Memory Usage
check_memory() {
    echo ""
    echo "---------- MEMORY USAGE ----------"

    free -h | awk 'NR==2 {
        printf "Total Memory: %s\nUsed Memory: %s\nAvailable Memory: %s\n", $2, $3, $7
    }'
}

#Disk Space
check_disk() {
    echo ""
    echo "---------- DISK SPACE ----------"

    df -h --output=source,size,used,avail,pcent,target -x tmpfs -x devtmpfs
}

#System Uptime
check_uptime() {
    echo ""
    echo "---------- SYSTEM UPTIME ----------"

    uptime -p
}

#Running Processes
check_processes() {
    echo ""
    echo "---------- RUNNING PROCESSES ----------"

    echo "Total Processes:"
    ps -e --no-headers | wc -l

    echo ""
    echo "Top 5 Processes by CPU Usage:"
    ps -eo pid,comm,%cpu,%mem --sort=-%cpu | head -n 6
}

#Network Connectivity
check_network() {
    echo ""
    echo "---------- NETWORK CONNECTIVITY ----------"

    if ping -c 2 -W 2 8.8.8.8 > /dev/null 2>&1; then
        echo "Internet Connectivity: ONLINE"
    else
        echo "Internet Connectivity: OFFLINE"
    fi
}

#System Load
check_load() {
    echo ""
    echo "---------- SYSTEM LOAD ----------"

    uptime | awk -F'load average:' '{print "Load Average:" $2}'
}

#Main Function
main() {
    print_header

    check_cpu
    check_memory
    check_disk
    check_uptime
    check_processes
    check_network
    check_load

    echo ""
    echo "=========================================="
    echo "       HEALTH CHECK COMPLETED"
    echo "=========================================="
}

# ==========================================
# AGENT MODE
# The Health Agent sends this same script to every server over SSH.
#   check.sh --agent                       all metrics, one per line (tab separated)
#   check.sh --investigate name[,name...]  extra read-only evidence for troubleshooting
# Both modes only read information. They never change the server.
# ==========================================

emit() { local IFS=$'\t'; printf '%s\n' "$*"; }

limit() {
    local secs=$1; shift
    if command -v timeout > /dev/null 2>&1; then timeout "$secs" "$@"; else "$@"; fi
}

#busy, total and waiting-for-disk CPU time since boot
cpu_ticks() { awk '/^cpu /{t=0; for (i=2;i<=9;i++) t+=$i; print t-$5-$6, t, $6; exit}' /proc/stat; }

#bytes received and sent on real network cards (loopback and container bridges are skipped)
net_bytes() {
    awk 'NR>2 {sub(/^ +/,""); split($0,a,":"); n=a[1]; split(a[2],f," ");
         if (n!="lo" && n !~ /^(veth|docker|br-|virbr|cni|flannel|cali|tun|tap)/) {r+=f[1]; t+=f[9]}}
         END {printf "%.0f %.0f\n", r, t}' /proc/net/dev
}

#pid, cpu time and memory pages of every process
proc_ticks() {
    cat /proc/[0-9]*/stat 2>/dev/null | awk '{
        o=index($0,"("); c=0; for (i=length($0); i>0; i--) if (substr($0,i,1)==")") {c=i; break}
        if (!o || !c) next
        pid=$1; name=substr($0,o+1,c-o-1); gsub(/[\t ]/,"_",name)
        split(substr($0,c+2),f," "); print pid, f[12]+f[13], f[22], f[1], f[2], name }'
}

agent_mode() {
    [ -r /proc/stat ] || { echo "This is not a Linux server (/proc is missing)." >&2; exit 3; }
    local os="Linux" c1 c2 n1 n2 p1 p2 t1 t2 hz page cores
    [ -r /etc/os-release ] && os=$(. /etc/os-release; echo "${PRETTY_NAME:-Linux}")
    hz=$(getconf CLK_TCK 2>/dev/null || echo 100)
    page=$(getconf PAGESIZE 2>/dev/null || echo 4096)
    cores=$(grep -c '^processor' /proc/cpuinfo); [ "$cores" -gt 0 ] 2>/dev/null || cores=1

    emit host "$(hostname 2>/dev/null || cat /proc/sys/kernel/hostname)"
    emit os "$os"
    emit cores "$cores"
    emit uptime "$(awk '{print int($1)}' /proc/uptime)"

    #Two readings, two seconds apart, give the current rates
    t1=$(awk '{print $1}' /proc/uptime); c1=$(cpu_ticks); n1=$(net_bytes); p1=$(proc_ticks)
    sleep 2
    t2=$(awk '{print $1}' /proc/uptime); c2=$(cpu_ticks); n2=$(net_bytes); p2=$(proc_ticks)

    echo "$c1 $c2" | awk '{t=$5-$2; if (t<=0) t=1; printf "cpu\t%.1f\niowait\t%.1f\n", 100*($4-$1)/t, 100*($6-$3)/t}'
    echo "$n1 $n2 $t1 $t2" | awk '{s=$6-$5; if (s<=0) s=1; r=($3-$1)/s; t=($4-$2)/s; if (r<0) r=0; if (t<0) t=0; printf "net\t%.0f\t%.0f\n", r, t}'
    awk '{printf "load\t%s\t%s\t%s\n", $1, $2, $3}' /proc/loadavg
    awk '/^MemTotal:/{t=$2} /^MemAvailable:/{a=$2;h=1} /^MemFree:/{f=$2} /^Buffers:/{b=$2} /^Cached:/{c=$2} /^SwapTotal:/{st=$2} /^SwapFree:/{sf=$2}
         END {if (!h) a=f+b+c; printf "mem\t%d\t%d\nswap\t%d\t%d\n", t, a, st, sf}' /proc/meminfo

    #Each real disk once: device, size, used, available, mount (KB)
    limit 10 df -lkP 2>/dev/null | awk 'NR>1 && $2>0 && $1 !~ /^(tmpfs|devtmpfs|shm|efivarfs|udev|none|rootfs|\/dev\/loop)/ {
        m=$6; for (i=7;i<=NF;i++) m=m" "$i
        if ($1=="overlay" && m!="/") next
        if (m ~ /^\/(snap|proc|sys|dev|run|usr\/lib\/wsl)\//) next
        if (!seen[$1]++) printf "disk\t%s\t%s\t%s\t%s\n", m, $2, $3, $4}'

    #Busiest and largest processes, using CPU used during the two seconds
    local mem_kb; mem_kb=$(awk '/^MemTotal:/{print $2}' /proc/meminfo)
    local ranked
    ranked=$({ echo "$p1" | sed 's/^/A /'; echo "$p2" | sed 's/^/B /'; } | awk -v hz="$hz" -v pg="$page" -v mk="$mem_kb" -v a="$t1" -v b="$t2" '
        BEGIN {s=b-a; if (s<=0) s=1}
        $1=="A" {old[$2]=$3; next}
        $1=="B" {n++; if ($5=="Z") z++; if ($2 in old) c=100*($3-old[$2])/hz/s; else c=100*$3/hz/s
                 if (c<0) c=0
                 printf "P %d %.1f %.1f %s %d\n", $2, c, 100*$4*pg/1024/mk, $7, ($6==2 || $2==2)}
        END {printf "N %d %d\n", n, z}')
    echo "$ranked" | awk '$1=="N"{printf "procs\t%d\t%d\n", $2, $3}'
    { echo "$ranked" | grep '^P' | sort -k3,3nr | head -n 6
      echo "$ranked" | grep '^P' | sort -k4,4nr | head -n 6; } | awk '!s[$2]++' |
    while read -r _ pid cpu mem name _; do
        [ -d "/proc/$pid" ] || continue
        local user cmd since
        user=$(stat -c %U "/proc/$pid" 2>/dev/null)
        cmd=$(tr '\0\t\n' '   ' < "/proc/$pid/cmdline" 2>/dev/null | cut -c1-200)
        since=$(ps -o etime= -p "$pid" 2>/dev/null | tr -d ' ')
        emit proc "$pid" "${user:--}" "$cpu" "$mem" "${since:--}" "$name" "${cmd:-[$name]}"
    done
    emit names "$(echo "$ranked" | awk '$1=="P" && !$6 {print $5}' | sort -u | tr '\n' ' ')"

    if command -v systemctl > /dev/null 2>&1; then
        limit 5 systemctl list-units --failed --no-legend --plain 2>/dev/null | awk '{print "failed\t"$1}'
    fi
    if ! command -v ping > /dev/null 2>&1; then emit internet unknown
    elif ping -c 1 -W 2 8.8.8.8 > /dev/null 2>&1; then emit internet online
    else emit internet offline; fi
    emit end ok
}

system_log() {
    if command -v journalctl > /dev/null 2>&1 && [ -n "$(limit 10 journalctl -n 1 --no-pager -q 2>/dev/null)" ]; then
        limit 15 journalctl --no-pager -q -o short-iso "$@" 2>/dev/null
    else
        for f in /var/log/syslog /var/log/messages; do
            [ -r "$f" ] && { tail -n 3000 "$f"; return; }
        done
        echo "(The logs could not be read. Add this user to the 'adm' or 'systemd-journal' group to allow it.)"
    fi
}

investigate_one() {
    case "$1" in
        processes) ps -eo pid,ppid,user,stat,pcpu,pmem,etime,args --sort=-pcpu 2>/dev/null | cut -c1-200 | head -n 25 ;;
        errors)    system_log --since "-2h" -p warning | grep -iE 'error|fail|warn|crit|denied|timeout|refused|killed|panic|segfault|could not' | cut -c1-260 | tail -n 50 ;;
        kernel)    { limit 5 dmesg 2>/dev/null || system_log -k --since "-24h"; } | grep -vi 'command line' | grep -iE 'out of memory|oom|killed process|I/O error|segfault|throttl|hung|panic|link is|could not be read' | cut -c1-260 | tail -n 25 ;;
        logins)    { [ -r /var/log/auth.log ] && tail -n 3000 /var/log/auth.log || system_log -u ssh -u sshd --since "-2h"; } | grep -iE 'failed password|invalid user|accepted|could not be read' | cut -c1-200 | tail -n 25 ;;
        services)  limit 5 systemctl list-units --failed --no-legend --plain 2>/dev/null | head -n 20 ;;
        disk)      echo "Largest folders (KB):"
                   limit 20 du -xk -d 3 / 2>/dev/null | sort -nr | head -n 15
                   echo "Large files changed in the last day (KB):"
                   limit 15 find /var /home /tmp /opt /srv /root -xdev -type f -size +50M -mtime -1 -printf '%k\t%p\n' 2>/dev/null | sort -nr | head -n 10
                   echo "File slots (inodes):"; limit 5 df -iP / 2>/dev/null ;;
        network)   echo "Connections per remote address:"
                   limit 5 ss -Htn state established 2>/dev/null | awk '{print $NF}' | sed 's/:[0-9]*$//' | sort | uniq -c | sort -nr | head -n 10
                   echo "Connections per local port:"
                   limit 5 ss -Htn state established 2>/dev/null | awk '{print $(NF-1)}' | sed 's/.*://' | sort | uniq -c | sort -nr | head -n 10
                   echo "Traffic per network card (bytes received, sent):"
                   awk 'NR>2 {sub(/^ +/,""); sub(/:/," "); print $1, $2, $10}' /proc/net/dev ;;
        cron)      system_log --since "-2h" | grep -iE 'cron|\.timer|Started|anacron' | cut -c1-200 | tail -n 20 ;;
        process:*) local pid=${1#process:}
                   case "$pid" in ''|*[!0-9]*) return ;; esac
                   [ -d "/proc/$pid" ] || { echo "Process $pid is no longer running."; return; }
                   ps -o pid,ppid,user,lstart,pcpu,pmem,nlwp,args -p "$pid" 2>/dev/null | cut -c1-300
                   echo "Program file: $(readlink "/proc/$pid/exe" 2>/dev/null || echo 'not readable by this user')"
                   echo "Service: $(sed -n 's/.*\/\([^\/]*\.\(service\|scope\)\).*/\1/p' "/proc/$pid/cgroup" 2>/dev/null | head -n 1)"
                   system_log "_PID=$pid" | grep -F "[$pid]" | cut -c1-260 | tail -n 15 ;;
    esac
}

investigate_mode() {
    local item
    for item in ${1//,/ }; do
        echo "@@ $item"
        investigate_one "$item"
    done
}

#Execute the main function
case "${1:-}" in
    --agent)       export LC_ALL=C; agent_mode < /dev/null ;;
    --investigate) export LC_ALL=C; investigate_mode "${2:-}" < /dev/null ;;
    *)             main ;;
esac
