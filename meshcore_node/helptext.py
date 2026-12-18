"""Plain-language help: a one-line help for every row (shown in the bottom line) and a longer
page for every top-level item (the Help item, or H on a row)."""

ROLE_NAMES = {"observer": "Read only", "chat": "Chat", "operator": "Manage contacts",
              "admin": "Full control"}
ROLE_HELP = {
    "observer": "Can look (status, contacts, messages) but change nothing.",
    "chat": "Read only, plus send and receive messages.",
    "operator": "Chat, plus edit contacts and set the node's clock.",
    "admin": "Everything an app can do, except the private key and factory reset.",
}

ROW = {
    "Running": "Turns the MeshCore node on or off. Off frees the radio for other apps.",
    "Start at boot": "Start the node by itself whenever the device powers up.",
    "Restart": "Stop and start the node. Use it if the phone app cannot connect.",
    "Status": "Name, contacts and who is connected, read from the node.",
    "Use Bluetooth": "Lets the MeshCore phone app connect to this node. The radio itself is in Settings.",
    "Pair new phone": "Opens pairing for 2 minutes. A new phone can only pair while it is open.",
    "Pairing method": "Code: a 6-digit code shows here. Button: just tap Pair on the phone.",
    "Enabled": "Lets several apps use the node at once: MeshTerm, Home Assistant, monitoring.",
    "Access ports": "Each port is one door into the node, with its own permissions.",
    "Add port": "Add a door with its own number. It starts local only and read only.",
    "Port": "The number an app connects to. 1024 to 65535.",
    "Permissions": "What an app on this port may do.",
    "Allowed from": "Only these addresses may connect. Empty means anyone who can reach the port.",
    "Reachable from": "Ports here are only reachable from this device. Opening one is not offered yet.",
    "Remove": "Delete this access port. Apps using it lose their connection.",
}

PAGES = {
    "Node": [
        "The node is the MeshCore radio program on this device (Cap LoRa-1262).",
        "Running: on or off. Off frees the radio for another app.",
        "Start at boot: start the node by itself at power-up.",
        "Restart: stop and start again; try it if the phone app cannot connect.",
        "Status: the node's name, how many contacts it holds and who is connected.",
        "Name, radio settings, channels and contacts are set in MeshTerm or the phone app.",
    ],
    "Phone app": [
        "Lets the MeshCore phone app talk to this node over Bluetooth.",
        "Use Bluetooth only turns the node's use of Bluetooth on or off. The Bluetooth radio itself "
        "is in the launcher's Settings, and paired phones are listed there too.",
        "Pair new phone opens pairing for 2 minutes. With the code method a 6-digit code appears "
        "here: type it on the phone when it asks.",
        "Pairing method: Code on screen is the safer choice; Pair button just asks the phone to confirm.",
    ],
    "Shared access": [
        "The node accepts one app at a time. Shared access (the proxy) lets several use it together, "
        "for example MeshTerm on this device, Home Assistant or monitoring.",
        "Each access port is its own door: a number, what it may do, and who may knock.",
        "Permissions: Read only, Chat, Manage contacts, Full control. Pick the least that works.",
        "Allowed from: a list of addresses. Empty means anyone who can reach the port. Ports start "
        "local only, reachable from this device alone, so the list matters once a port is opened "
        "to the network (not offered in this version).",
    ],
}
