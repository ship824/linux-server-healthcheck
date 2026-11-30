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

#Execute the main function
main