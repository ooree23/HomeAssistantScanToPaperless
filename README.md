![ha_badge](https://img.shields.io/badge/Compatibles_Scanners-AirScan_(eSCL)-orange)  
![ha_badge](https://img.shields.io/badge/Paperless_ngx-v3.6.3+_Compatible-gree)  
![ha_badge](https://img.shields.io/badge/Home_Assistant-2026.11.0+_Compatible-blue)  


# AirScan (eSCL) to Paperless-ngx, unofficial integration

Home Assistant integration to scan documents to Paperless-ngx effortless, without turning on your computer !  
It requires Home Assistant and Paperless-ngx to run on servers.  
Developped by Aurélien Tomassini (ooree23).

<img src="docs/workflow.svg" width="600px"/> 

## Features

- Speech to scan to Paperless-ngx
- Click to scan to Paperless-ngx
- Service to scan to Paperless-ngx : any other HA event can also start a scan via automations
- Pending folder if Paperless-ngx is temporary not available, to keep the scans and retry upload later
- Sensors to follow current status, and different counters for stats
- English, French, more to come...


> [!IMPORTANT]
> Tested only with my own HP scanner, that supports AirScan / eSCL.  
> It should work on any scanner that supports this protocol.  
> This version for now supports platen scanning, not tested on automatic document feeder yet.

> [!NOTE]
> By default, if you ask your scanner to scan for more than one page, it waits for 15 seconds between each page for you to be able to change the current page on the scanner. This duration can be changed when calling the service. The current step sensor shows when you should put the new page in the scanner, and when it's scanning.



## Installation

Search for `"AirScan to Paperless-ngx"` in HACS / Home Assistant Marketplace,  
when this repository will be approved by HACS administrators,  
or simply click on this button :

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=ooree23&repository=HomeAssistantScanToPaperless&category=integration)

### Requirements

1. A scanner that supports AirScanner (eSCL), that can be reached by Home Assistant
2. A Paperless-gnx hosted somewhere with an API key, also reachable by Home Assistant


### Setting the bridge

1. Add new integration, and search for "AirScan to Paperless-ngx",  
  or simply use the below button :<br><br>
  [![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=airscan_to_paperlessngx)<br><br>
2. Fill out the form, with the two trackers (or IP or domain), the API key for Paperless-ngx, and its port.
  > [!WARNING]
  > If you want to use voice/text Assist, there are two options:
  > - Let the integration auto install/update/remove the sentences (by turning ON the option).  
  >   Any custom edit will stay untouched (but an update entity will ask you if you want to update to the integration version - you can ignore it, or accept to override your version to the integration one).
  > - Or manually install/customize the sentences from `/config/custom_components/airscan_to_paperlessngx/custom_sentences/<lang>/airscan_to_paperlessngx.yaml` to `/config/custom_sentences/<lang>/airscan_to_paperlessngx.yaml`
3. You're done, you can start a scan (with buttons, or voice intent) ! It will create (pages merged) PDFs, and try to send this new PDF to Paperless.
  > [!TIP]
  > If Paperless-ngx is down or rejects the document, the PDF is stored in `config/airscan_to_paperlessngx/pending_scans` for later retries.


## Devices, sensors, dashboard


Dashboard example :  
![](docs/productPage.png)