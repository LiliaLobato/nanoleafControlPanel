# Nanoleaf Control Panel

## Deploying a new version

After pushing to `main`, always update the Pi by running `bash ~/nanoleafControlPanel/update.sh` there. Don't run `git pull` or `git reset` by hand: the script also restarts `cydxp-bridge`, the CYD display's service, which otherwise keeps running the old phase code. It is part of every deploy, so there's no need to ask about the restart separately. It restarts the service, not the Pi.

If the script reports an error, the deploy is not finished.
