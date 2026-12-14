# Ein bestehendes Projekt an Digestwerk anschließen

Arbeite im aktuellen Checkout. Nutze [Digestwerk](https://github.com/mbuechner/digestwerk) als Referenz und implementiere den Umbau. Ermittle zuerst aus Quellcode, CI und Git-Historie, welche Dienste ausgeliefert werden, wie man sie baut und testet und woran der Betrieb ihre Bereitschaft erkennt.

Übernimm Lockfiles, Paketmanager, Build-Kontexte und Zielarchitektur des Projekts. Binde das gemeinsame Renovate-Preset ein und pinne den wiederverwendbaren Workflow auf eine geprüfte Commit-SHA. Konfiguriere jeden Dienst passend. Prüfe bei einem Worker oder Batch-Job, welche native Betriebsprobe funktioniert. Wenn der Workflow dafür eine Erweiterung braucht, begründe und teste sie.

Führe einen Bibliothekspatch vom Renovate-PR über den veröffentlichten Git-Release bis zum Image-Digest. Prüfe CycloneDX-Inventar für App und Betriebssystem, Scan und Signatur vor der Freigabe. Belege den Basiswechsel mit genau einem Build, den Rescan ohne Neubau, den wiederkehrenden Blocker mit einer Meldung und stabilem Rolling-Tag sowie den Rollback zum letzten gesunden Digest einschließlich Pod-`imageID`.

Übernimm geeignete Digest- und Patch-Updates nach den Pflichtchecks. Lass Hauptversionen zur Prüfung offen. Nutze für Live-Rollouts den freigegebenen Test-Namespace. Fehlt er, teste bis GHCR. Dokumentiere Befehle, Digests, Nachweise und offene Prüfungen kurz in der README.
