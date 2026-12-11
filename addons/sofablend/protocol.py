# SPDX-License-Identifier: GPL-3.0-or-later
import json


def send_message(stream, message):
    stream.write(json.dumps(message, allow_nan=False).encode("utf-8") + b"\n")
    stream.flush()


def receive_message(stream):
    line = stream.readline()
    if not line:
        raise EOFError("SOFA worker connection closed")
    return json.loads(line)
