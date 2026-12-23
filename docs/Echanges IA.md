> Je pense que le mieux serait que je crée moi même une intégration custom qui prenne :- un device tracker (l'imprimante HP) pour avoir son ip dynamique - un device tracker (mon NUC sur lequel sera paperless) + une api key- si possible que cette intégration auto déclare la commande vocale -> a la détection, il lance un scan (là je sais pas comment... Mon imprimante est détectée par home assistant avec IPP + avec l'intégration HP mais aucune action de scan)- ça enverrait ensuite le PDF a l'API paperless



C’est une approche cohérente : l’intégration **IPP** et l’intégration **HP** dans Home Assistant servent principalement à l’impression et au suivi des niveaux d’encre/statut, pas à lancer une numérisation. Sur le réseau local, la plupart des scanners HP récents compatibles AirPrint/eSCL exposent le protocole **eSCL (AirScan)** via HTTP ou HTTPS, ce qui permet de piloter un scan en Python sans PC.

Voici comment architecturer votre intégration personnalisée (`custom_components/paperless_hp_scan/`) et résoudre les points clés.

### 1. Récupérer les IP dynamiques depuis les `device_tracker`

Dans votre `ConfigFlow`, demandez deux sélecteurs d’entités `device_tracker` (pour l’imprimante HP et le NUC) ainsi que le jeton API Paperless (et éventuellement le port/protocole).

- **Lecture de l’IP :** Selon votre intégration routeur/box, l’adresse IP peut se trouver dans `state.attributes.get("ip_address")` ou `state.attributes.get("ip")`, voire pas du tout dans les attributs si le tracker ne remonte que l’état `home`/`not_home`.
- **Sécurité / résilience :** Prévoyez un repli (ex. une IP de secours ou une vérification avant chaque requête) si l’entité est `unavailable` ou ne contient pas d’attribut IP.
- **Vérification :** Dans *Outils de développement > États*, inspectez l’entité `device_tracker` de l’imprimante et vérifiez qu’un attribut contenant l’adresse IP locale est bien présent.

### 2. Déclencher le scan sur l’imprimante HP (eSCL / AirScan)

Sur la majorité des imprimantes/scanners HP récents supportant eSCL :

1. **Vérifier l’endpoint eSCL :** Testez dans un navigateur ou via `curl` sur le réseau local l’accès à `http://<IP_IMPRIMANTE>/eSCL/ScannerCapabilities` ou `https://<IP_IMPRIMANTE>:443/eSCL/ScannerCapabilities` (souvent en certificat auto-signé en HTTPS, d’où l’intérêt d’un client HTTP configuré en conséquence).

2. **Lancer un job de scan :** Envoyez une requête `POST` XML (`ScanSettings`, en demandant `application/pdf` si le scanner le supporte, ou une image à convertir en PDF) vers `/eSCL/ScanJobs`.

3. **Récupérer le document :** L’en-tête `Location` de la réponse indique l’URL du travail ; interrogez `<Location>/NextDocument` (avec `aiohttp` dans votre intégration) jusqu’à recevoir le flux binaire du scan.
- **Vérification :** Un appel réussi à `ScannerCapabilities` renvoie un XML décrivant la vitre/chargeur (ADF) et les formats pris en charge ; un scan complet renvoie un fichier non vide.

### 3. Envoyer le PDF vers l’API Paperless-ngx

Une fois le PDF récupéré en mémoire :

- **Endpoint :** `POST http://<IP_NUC>:<PORT>/api/documents/post_document/`
- **Authentification :** En-tête `Authorization: Token <VOTRE_API_TOKEN>`.
- **Corps de requête :** `multipart/form-data` contenant le champ `document` (le fichier PDF), et optionnellement `title`, `correspondent`, `document_type` ou `tags` selon vos besoins.
- **Vérification :** L’API retourne un code HTTP `200` ou `202` avec l’identifiant de tâche/document, et le fichier apparaît dans l’interface Paperless après traitement OCR.

### 4. Auto-déclarer la commande vocale dans Home Assistant

Pour que votre intégration apporte sa propre commande vocale sans obliger à tout recréer manuellement à chaque fois :

- **Phrases de déclenchement (`sentences/`) :** Home Assistant charge automatiquement les fichiers de phrases définis sous `custom_components/<domaine>/sentences/<langue>/` au démarrage, ou vous pouvez utiliser les déclencheurs de conversation / intents côté intégration selon votre version de Home Assistant (les mécanismes d’intents et d’outils LLM ayant évolué entre 2025 et 2026).
- **Bon réflexe :** Associez la phrase (ex. *« scanne le document »* ou *« envoie le scan à paperless »*) à une action/intent de votre intégration qui exécute le workflow complet (résolution IP -> scan eSCL -> envoi Paperless) et renvoie une réponse vocale courte (succès ou erreur).
- **Vérification :** Ouvrez **Assist** dans Home Assistant et saisissez ou dictez la phrase : vous devez voir l’intention correspondre et le scan démarrer.​



> Après envoi d'un screenshort avec le XML :
> http://npifc6d80.local/eSCL/ScannerCapabilities



Votre scanner est un **HP LaserJet MFP M28w** et il gère directement le format `**application/pdf**` sur la vitre (`**Platen**`). Vous n’aurez donc pas besoin de convertir d’im​age en PDF côté Python.

Voici les paramètres exacts relevés dans la réponse XML pour configurer vos requêtes `ScanSettings` :

- **Modèle et source :** `HP LaserJet MFP M28w` avec source `Platen` (vitre) et dimensions max `2550` x `3508` (en unités eSCL, 1/300e de pouce)
- **Format de sortie :** `application/pdf` (supporté nativement dans `DocumentFormat` et `DocumentFormatExt`)
- **Modes couleur & types :** `RGB24` ou `Grayscale8` ; `ContentType` : `Photo`, `Text` ou `TextAndPhoto`
- **Résolutions discrètes :** `200`, `300` ou `600` dpi (`XResolution` / `YResolution`)
- **Intentions (`Intent`) :** `Document`, `Photo`, `Preview` ou `TextAndGraphic`

### Exemple de XML `ScanSettings` à envoyer en `POST` sur `/eSCL/ScanJobs`

<?xml version="1.0" encoding="UTF-8"?>

<scan:ScanSettings xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03"
                   xmlns:pwg="http://www.pwg.org/schemas/2010/xmlschema">
  <pwg:Version>2.63</pwg:Version>
  <scan:Intent>Document</scan:Intent>
  <pwg:InputSource>Platen</pwg:InputSource>
  <scan:ColorMode>Grayscale8</scan:ColorMode>
  <scan:XResolution>300</scan:XResolution>
  <scan:YResolution>300</scan:YResolution>
  <pwg:DocumentFormat>application/pdf</pwg:DocumentFormat>
</scan:ScanSettings>

*Vérification :* Envoyez ce XML avec l’en-tête `Content-Type: application/xml` vers `[[http://NPIFC6D80.local/eSCL/ScanJobs](http://NPIFC6D80.local/eSCL/ScanJobs)](http://NPIFC6D80.local/eSCL/ScanJobs%5D(http://NPIFC6D80.local/eSCL/ScanJobs))` (ou l’IP de l’imprimante) : la vitre doit se déplacer et le serveur doit répondre en `201 Created` avec l’URL du job dans l’en-tête `Location`.


> http://npifc6d80.local/eSCL/ScannerStatus