"""Curated tool and parameter descriptions for the exposed Home Assistant MCP tools.

These texts are merged into the upstream OpenAPI spec by shim.py and replace whatever
mcpo/Home Assistant ships. The goal is a smaller prompt footprint and fewer tool-call
errors: one short line per tool, and a description for every parameter the model has to
fill in (the upstream schema documents most of them poorly).

Structure:
    TOOL_OVERLAY[tool_name] = {"description": str, "params": {param_name: str}}

Only keys that exist in the upstream schema are applied; unknown tools and unknown
parameters are ignored silently, so this file can be extended without breaking the
proxy when the upstream tool set changes.
"""

TOOL_OVERLAY = {
    "HassTurnOn": {
        "description": (
            "Turn on, open, or lock a device or entity. Target a room with area/floor "
            "or a specific device with name."
        ),
        "params": {
            "area": "Area or room name, e.g. 'Kitchen'.",
            "floor": "Floor name, e.g. 'Ground floor'.",
            "name": "Friendly name of the device or entity.",
            "domain": "Entity domains to match, e.g. ['light', 'cover', 'switch'].",
            "device_class": (
                "Device classes to match, e.g. ['blind', 'window', 'outlet']."
            ),
        },
    },
    "HassTurnOff": {
        "description": (
            "Turn off, close, or unlock a device or entity. Target a room with "
            "area/floor or a specific device with name."
        ),
        "params": {
            "area": "Area or room name, e.g. 'Kitchen'.",
            "floor": "Floor name, e.g. 'Ground floor'.",
            "name": "Friendly name of the device or entity.",
            "domain": "Entity domains to match, e.g. ['light', 'cover', 'switch'].",
            "device_class": (
                "Device classes to match, e.g. ['blind', 'window', 'outlet']."
            ),
        },
    },
    "HassSetPosition": {
        "description": "Move a cover, blind, curtain, shutter, or valve to a position.",
        "params": {
            "position": "Target position: 0 fully closed, 100 fully open.",
            "area": "Area or room name, e.g. 'Kitchen'.",
            "floor": "Floor name, e.g. 'Ground floor'.",
            "name": "Friendly name of the device or entity.",
            "domain": "Entity domains to match, e.g. ['cover', 'valve'].",
            "device_class": (
                "Device classes to match, e.g. ['blind', 'curtain', 'shutter']."
            ),
        },
    },
    "HassStopMoving": {
        "description": "Stop a moving cover, blind, curtain, or shutter.",
        "params": {
            "area": "Area or room name, e.g. 'Kitchen'.",
            "floor": "Floor name, e.g. 'Ground floor'.",
            "name": "Friendly name of the device or entity.",
            "domain": "Entity domains to match, e.g. ['cover'] with domain.",
            "device_class": "Device classes to match, e.g. ['blind', 'curtain'].",
        },
    },
    "HassCancelAllTimers": {
        "description": "Cancel all timers in an area.",
        "params": {
            "area": "Area or room name, e.g. 'Kitchen'.",
        },
    },
    "HassClimateSetTemperature": {
        "description": "Set the target temperature of a climate device.",
        "params": {
            "temperature": "Target temperature in degrees Celsius.",
            "area": "Area or room name, e.g. 'Bedroom'.",
            "floor": "Floor name, e.g. 'Upper floor'.",
            "name": "Friendly name of the climate device.",
        },
    },
    "HassLightSet": {
        "description": "Set brightness, color, or color temperature of a light.",
        "params": {
            "brightness": "Brightness percentage, 0 (off) to 100 (full).",
            "color": "Color name or value, e.g. 'red' or 'FF0000'.",
            "temperature": "Color temperature in Kelvin.",
            "area": "Area or room name, e.g. 'Kitchen'.",
            "floor": "Floor name, e.g. 'Ground floor'.",
            "name": "Friendly name of the light.",
            "domain": "Entity domains to match, normally ['light'].",
        },
    },
    "HassVacuumStart": {
        "description": "Start a vacuum cleaning run.",
        "params": {
            "area": "Area or room name to clean.",
            "floor": "Floor name to clean.",
            "name": "Friendly name of the vacuum.",
        },
    },
    "HassVacuumReturnToBase": {
        "description": "Send a vacuum back to its dock.",
        "params": {
            "area": "Area or room name of the vacuum.",
            "floor": "Floor name of the vacuum.",
            "name": "Friendly name of the vacuum.",
        },
    },
    "GetDateTime": {
        "description": "Get the current date and time.",
    },
    "GetLiveContext": {
        "description": (
            "Get the current state of devices, sensors, and entities in the home."
        ),
    },
}
