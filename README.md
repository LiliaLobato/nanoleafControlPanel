# Nanoleaf Control Panel

The nanoleaf app is bad, like really really bad. Trash :skull: I was unable to connect to it, it turns off my lights at random and its buggy.

I been using the __Nanoleaf API__: https://forum.nanoleaf.me/docs/openapi for about a year and its amazing! But each time I want to change colors, I have to open my laptop and make quick http request.


## Expected final product
Fully automate the Nanoleaf light using cronJobs in a Rasphberry Pi.
- Script to turn on/off a device based on the local sunset/sundown and my sleep pattern :zzz: (Ideally it should gradually turn on and off).
  - When the day is cloudy, or raining it should start lights earlier.
  - During the day it also turns on when the room itself is dim — estimated from the sun's position, cloud cover, and the window's orientation + obstruction, against a per-season (winter/summer) setpoint — and the brightness scales with how dark it is. A manual on/off during the day is remembered until the evening routine (a manual-off is overridden only in genuinely dark weather).
  - The night light should have a warm hue tone with red undertones, cozy vibes.
  - The morning light should have a cold hue tone with blue undertones, wake me up energy vibes.
  - The sleep time should be configurable with default value 10:30pm and hard cutoff at 11pm
  - The wake up time should be configurable but the lights should be all up at 7am as default.
- Script to handle power consumption on large nanoleaf setups.
- Control panel to interact with the basic setup (change color, brightness, hue, etc) using an [esp32 cheap yellow display](https://github.com/witnessmenow/ESP32-Cheap-Yellow-Display).

## Future features
- Method to handle power consumption on large nanoleaf setups. The panels at the end of my setup flicker. (An earlier "current guard" that sparkle-scattered brightness to spread peak current was removed from the controller; the sparkle effect remains as dead code, reachable via `nanoleaf-cli preview sparkle`, in case it's worth revisiting.)

## Effect mode
Party mode, but with one of the effects already saved on the lamp (the ones you make in the Nanoleaf app) instead of a color. The effect stays on until the end time, then the schedule takes over again.

```bash
nanoleaf-cli effect list                                   # what's saved on the lamp, running one marked
nanoleaf-cli effect apply "Northern Lights" --until 23:30  # --until defaults to party_default_end
nanoleaf-cli effect stop
```

- Effect names come from the lamp, not from this repo. `effect list` shows what you can use.
- There's no fade. The effect just runs until the end time.
- `effect stop` clears effect mode and the lamp goes back to the schedule within one cron tick (about 2 min).
- Turning the lamp off by hand, or the morning ramp, cancels it.

## Failure causes
When the lamp or the weather API fails, the controller keeps a short cause so other tools (the CYD display) can say what went wrong:

- `state.json` `last_error.code`: `timeout`, `refused`, `error`, `bad reply`, or the lamp's HTTP status (`401` means the auth token was rejected).
- `state.json` `weather_failure_state.last_failure_code`: same codes for OpenWeather (`401` means the API key was rejected). Cleared after a good fetch.
- CLI commands that fail on the lamp print a second line, `cause: <code>`, on stderr.

## Updating the Pi
After pushing to `main`, run this on the Pi:

```bash
bash ~/nanoleafControlPanel/update.sh
```

It updates the code, restarts the display's service (`cydxp-bridge`) so the screen uses the new version too, and checks that it came back.

## Content
__nanoleafLight__ and __nanoleafMicro__  are sub versions of the wrapper for the Nanoleaf OpenAPI. They provide the very basic functions available. 

__openWeather__ is a wrapper for the openWeather /weather endpoint. 

## Prerequisites
- You must know the IP address of the Nanoleaf device. Please refer to [Nanoleafapi Discovery()](https://nanoleafapi.readthedocs.io/en/latest/api.html#module-discovery) for help.
- You must know the latitude and longitude of your location. Please refer to [openWeather Geocoding API](https://openweathermap.org/api/geocoding-api?collection=other#direct) for help.
- You must have an authentication token for your nanoleaf device. Please refer to [Nanoleafapi generate_auth_token()](https://nanoleafapi.readthedocs.io/en/latest/methods.html#user-management) for help.
- You must have an authentication token for openWeather. Please refer to [OpenWeather api keys](https://home.openweathermap.org/api_keys) for help.
