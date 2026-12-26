![ha_badge](https://img.shields.io/badge/AirScan/eSCL-Scanners_Compatible-orange)  
![ha_badge](https://img.shields.io/badge/Paperless_ngx-v3.6.3+_Compatible-gree)  
![ha_badge](https://img.shields.io/badge/Home_Assistant-2026.11.3+_Compatible-blue)  


# AirScan (eSCL) to Paperless-ngx, unofficial integration

Home Assistant integration to scan documents to Paperless effortless, without turning on your computer !  
It requires Home Assistant and Paperless to run on servers.  
Developped by Aurélien Tomassini (ooree23).

<img src="docs/workflow.svg" width="600px"/> 

## Features

- Speech to scan to Paperless
- Click to scan to Paperless
- Service to scan to Paperless
- Pending folder if Paperless is temporary not available, to keep the scans and retry upload later
- Sensors to follow current status, and different counters for stats
- English and French


> [!CAUTION]
> Tested only with my own HP scanner, that supports AirScan / eSCL.  
> It should work on any scanner that supports this protocol.  
> This version for now supports platen scanning, not tested on automatic document feeder yet.

> [!TIP]
> Note : by default, if you ask your scanner to scan for more than one page, it waits for 15 seconds between each page for you to be able to change the current page on the scanner. This duration can be changed when calling the service.



## Installation

Search for `"reMarkable"` in HACS / Home Assistant Marketplace,  
since this repository has been approved since Novembre 17th 2026 by HACS administrators,  
or simply click on this button :

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=ooree23&repository=HomeAssistantScanToPaperless&category=integration)

### Requirements

1. A scanner that supports AirScanner (eSCL)
2. A Paperless-gnx hosted somewhere with an API key


### Setting the bridge

1. Add new integration, and search for "AirScan to Paperless-ngx",  
  or simply use the below button :<br><br>
  [![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=airscan_to_paperlessngx)<br><br>
2. Fill out the form, with the two trackers, the API key for Paperless, and its port.
3. You're done, you can as a scan, that will create (merged) PDFs, and try to send them to Paperless.

> If Paperless-ngx is down or rejets the document, the PDF stay stored in `config\airscan_to_paperlessngx\pending_scans` for later retries.


## Devices, sensors, dashboard


Dashboard example :  
![](docs/productPage.png)