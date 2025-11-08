# bark
Completed Project. RPI connected to a USB speaker, needed a program that could power the connected infrastucture.

Put your folders with media mounted or symlinked within the /mnt/sounds folder, or configure that yourself within the code. I have my folders mounted using a cron script that runs on startup, then triggers the startup for the program within systemd. We use python's logging for being able to keep track of things that fail in the dark, but past that it is self policing.
