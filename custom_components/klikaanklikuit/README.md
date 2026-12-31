# KlikAanKlikUit

Integratie voor de KlikAanKlikUit / Trust ICS-2000 hub. Zie de [README in de hoofdmap](../../README.md) voor installatie, instellingen en uitleg.

Open het apparaat **Alarm Module** om het **Accessoireoverzicht** aan je dashboard toe te voegen. Voor één rij per accessoire kun je de [voorbeeldkaart](../../examples/alarm-accessories-card.yaml) gebruiken; zie de [dashboarduitleg](../../README.md#alarm-accessory-dashboard).

Onder **Instellingen → Apparaten & diensten → KlikAanKlikUit → Configureren** kun je:

- **Hoog en laag P1-tarief omwisselen** als de tarieven in Home Assistant omgekeerd zijn ten opzichte van je meter. Dit geldt voor verbruik én teruglevering, niet voor het actuele vermogen.
- **Alarmbediening inschakelen** en zelf een **alarmpincode voor Home Assistant** van 4–8 cijfers kiezen. Deze code is nodig om het alarm via Home Assistant in of uit te schakelen, en staat los van de KlikAanKlikUit-app. Laat het veld bij het wijzigen leeg om de huidige code te behouden. Als je alarmbediening uitzet, wordt de code gewist.
