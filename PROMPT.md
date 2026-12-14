# Ein bestehendes Projekt an Digestwerk anschließen

Arbeite im aktuellen Checkout. Nutze [Digestwerk](https://github.com/mbuechner/digestwerk) als Referenz und implementiere den Umbau. Ermittle zuerst aus Quellcode, CI und Git-Historie, welche Dienste ausgeliefert werden, wie man sie baut und testet und woran der Betrieb ihre Bereitschaft erkennt.

Übernimm Lockfiles, Paketmanager, Build-Kontexte und Zielarchitektur des Projekts. Binde das gemeinsame Renovate-Preset ein und pinne den wiederverwendbaren Workflow auf eine geprüfte Commit-SHA. Konfiguriere jeden Dienst passend. Prüfe bei einem Worker oder Batch-Job, welche native Betriebsprobe funktioniert. Wenn der Workflow dafür eine Erweiterung braucht, begründe und teste sie.

Führe einen Bibliothekspatch vom PR über den Release-Commit bis zum Image-Digest. Prüfe CycloneDX-Inventar, Scan und Signatur vor der Promotion. Belege vier Fälle: Basiswechsel mit genau einem Build, Rescan ohne Rebuild, wiederkehrender Blocker mit einer Meldung und unverändertem Rolling-Tag sowie Rollback zum letzten gesunden Digest einschließlich Pod-`imageID`.

Verwende für Live-Tests den freigegebenen Test-Namespace und dessen Secret-Verwaltung. Dokumentiere Befehle, Digests, Nachweise und noch offene Prüfungen kurz in der README.
