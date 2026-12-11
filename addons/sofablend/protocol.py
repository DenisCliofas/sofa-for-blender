# SPDX-License-Identifier: GPL-3.0-or-later
import json


def encode_message(message):
    return json.dumps(message, allow_nan=False).encode("utf-8") + b"\n"


def send_message(stream, message):
    stream.write(encode_message(message))
    stream.flush()


def receive_message(stream):
    line = stream.readline()
    if not line:
        raise EOFError("SOFA worker connection closed")
    return json.loads(line)
