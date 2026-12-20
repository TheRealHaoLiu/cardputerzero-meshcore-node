"""Plain-language help: a one-line help for every row (shown in the bottom line) and a longer
page for every Settings item (Help, or H on a row)."""

ROLE_NAMES = {"observer": "Read only", "chat": "Chat", "operator": "Manage contacts",
              "admin": "Full control"}
ROLE_HELP = {
    "observer": "Can look (status, contacts, messages) but change nothing.",
    "chat": "Read only, plus send and receive messages.",
    "operator": "Chat, plus edit contacts and set the node's clock.",
    "admin": "Everything an app can do, except the private key and factory reset.",
}

ROW = {
    # top level
    "Node": "The node's own settings: name, radio, TX power, position, adverts.",
    "Bluetooth": "The MeshCore phone app over Bluetooth, and pairing a new phone.",
    "Network": "TCP ports for MeshCore apps (MeshTerm, monitoring), and the metrics port.",
    "Statistics": "Record the numbers behind the graphs on this device.",
    "Service": "Turn the node on or off, and what happens when the Cap is removed.",
    "Help": "What every setting does, in plain words.",
    # Node
    "Name": "The name other nodes see in your adverts. Up to 31 bytes.",
    "Radio": "Frequency, bandwidth, spreading factor, coding rate. Must match your mesh.",
    "TX power": "How loud the node transmits, in dBm. Less saves battery, reaches less far.",
    "Position": "Where the node says it is, if it shares a position. Set or not set.",
    "Send advert": "Tell other nodes this one is here: nearby only, or flooded through repeaters.",
    # Bluetooth
    "Use Bluetooth": "Lets the MeshCore phone app connect. The radio itself is in the launcher's Settings.",
    "Pair new phone": "Opens pairing for 2 minutes. A new phone can only pair while it is open.",
    "Pairing method": "Code: a 6-digit code shows here. Button: just tap Pair on the phone.",
    # Network
    "Add port": "Add a TCP port. It starts on this device only, read only.",
    "Metrics port": "Numbers for Prometheus or Grafana (HTTP). This device only unless opened.",
    "Port": "The number an app connects to. MeshCore apps expect 5000.",
    "Permissions": "What an app on this port may do.",
    "Reachable from": "This device only, or also from the networks you tick (by interface).",
    "Allowed from": "Only these addresses may connect over the network. Empty: anyone there.",
    "Remove": "Delete this port. Apps using it lose their connection.",
    # Statistics
    "Record statistics": "Off: nothing is written to the SD card and the graphs stay empty.",
    "Keep for": "How long recorded numbers are kept. Older ones are deleted once a day.",
    # Service
    "Node running": "Turns the MeshCore node on or off. Off also turns the Cap's 5 V off.",
    "Start at boot": "Start the node by itself whenever the device powers up.",
    "When the Cap is removed": "Turn off, on again when back stops the node and starts it again when a Cap is seated.",
    "Restart": "Stop and start the node. Try it if the phone app cannot connect.",
}

PAGES = {
    "Status": [
        "The first page shows the node at a glance: its name, the start of its public key, the "
        "firmware, whether it runs, whether the LoRa Cap answers, the radio settings, Bluetooth "
        "and the network ports.",
        "Left and right page through the statistics: Signal, Traffic, Packet types, Airtime, "
        "Mesh, Clients and System. ENTER opens Settings.",
        "Graphs come from the numbers recorded on this device (Settings > Statistics). With "
        "recording off they say so, and the pages show live numbers only.",
    ],
    "Node": [
        "These are the node's own settings, the same ones the MeshCore phone app changes.",
        "Name: what other nodes see. Radio: frequency, bandwidth (BW), spreading factor (SF) "
        "and coding rate (CR). They must match the other nodes of your mesh: change them and "
        "this node hears no one until the others match.",
        "TX power: transmit power in dBm. Position: where the node says it is; the numbers "
        "show on its own page only.",
        "Send advert: tells other nodes this one exists. Nearby reaches nodes in direct range; "
        "Flood is passed on by repeaters.",
        "Every change shows the old and new value and asks before it is made.",
    ],
    "Bluetooth": [
        "Lets the MeshCore phone app talk to this node over Bluetooth.",
        "Use Bluetooth only turns the node's use of Bluetooth on or off. The Bluetooth radio "
        "itself is in the launcher's Settings, and paired phones are listed there too.",
        "Pair new phone opens pairing for 2 minutes. With the code method a 6-digit code "
        "appears here: type it on the phone when it asks.",
        "Pairing method: Code on screen is the safer choice; Pair button just asks the phone "
        "to confirm.",
    ],
    "Network": [
        "MeshCore apps call this a WiFi or TCP connection. Here each TCP port is one door into "
        "the node: a number, what it may do, and where it can be reached from.",
        "MeshCore apps (and MeshTerm) expect port 5000. One app per port works best: two apps on "
        "one port share one read position.",
        "Reachable from: This device only, or the network interfaces you tick (for example "
        "wlan0). A port stays closed on every interface you do not tick.",
        "Allowed from: a list of addresses that may connect over the network. Empty means "
        "anyone on the ticked interfaces. The companion protocol has no password, so open a "
        "port only on a network you trust.",
        "Permissions: Read only, Chat, Manage contacts, Full control. Pick the least that works.",
        "Metrics port: numbers for Prometheus or Grafana, with its own Reachable from.",
    ],
    "Statistics": [
        "With recording on, a small recorder notes the node's numbers once a minute and writes "
        "them to the SD card every 10 minutes, a few MB a day.",
        "Keep for: 1, 7, 30 or 90 days. Older numbers are deleted once a day.",
        "With recording off nothing is written, and the graphs say Recording is off.",
    ],
    "Service": [
        "Node running turns the MeshCore node on or off. Off turns the Cap's 5 V off too.",
        "When the Cap is removed: the node stops about 6 seconds after the Cap comes off, and the "
        "5 V goes off, so a pin out of place does no harm.",
        "Turn off, on again when back then waits with the 5 V off. When the header has been empty "
        "and a Cap is seated, it turns the 5 V on, checks that it is the Cap LoRa-1262 and starts "
        "the node. Another Cap gets one try for each seating; the 5 V goes off again at once.",
        "Turn off and stay off waits for you: seat the Cap, then turn the node on.",
        "If you turn the node on or off yourself, it does not start by itself.",
        "Keep running does not check for the Cap and leaves the 5 V on.",
    ],
}
