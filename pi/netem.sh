#!/usr/bin/env bash
# Emulate a bad network on the Pi with Linux tc/netem (needs sudo).
# netem acts on traffic LEAVING the interface (Pi -> phone): the GO messages and the pings.
# The RTT measurement sees the same extra delay, so compensation can still correct it,
# except when jitter/loss make delays unpredictable (that's the interesting experiment).
#
# Usage:
#   ./netem.sh wlan0 delay 50ms           fixed extra delay
#   ./netem.sh wlan0 jitter 100ms 30ms    100 ms +/- 30 ms
#   ./netem.sh wlan0 loss 5%              packet loss (TCP retransmits -> delay spikes)
#   ./netem.sh wlan0 show                 current rules
#   ./netem.sh wlan0 clear                back to normal
set -e
IF="${1:?interface, e.g. wlan0 or eth0}"
CMD="${2:-show}"

case "$CMD" in
  delay)  sudo tc qdisc replace dev "$IF" root netem delay "${3:?e.g. 50ms}" ;;
  jitter) sudo tc qdisc replace dev "$IF" root netem delay "${3:?e.g. 100ms}" "${4:?e.g. 30ms}" distribution normal ;;
  loss)   sudo tc qdisc replace dev "$IF" root netem loss "${3:?e.g. 5%}" ;;
  clear)  sudo tc qdisc del dev "$IF" root 2>/dev/null || true; echo "netem removed" ;;
  show)   tc qdisc show dev "$IF" ;;
  *) echo "unknown command: $CMD"; exit 1 ;;
esac
[ "$CMD" != "show" ] && tc qdisc show dev "$IF"
