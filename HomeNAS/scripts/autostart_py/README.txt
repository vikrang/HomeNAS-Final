HomeNAS - boot scripts

Drop *.py files in this folder. The hub starts each one when it
starts (including at boot when the hub task runs), and logs their
output to data\logs\<script-name>.log.

Files whose name starts with _ are ignored. Scripts run with the
same Python that runs the hub and, at boot, as SYSTEM - so they
must be headless (no windows or desktop interaction).
