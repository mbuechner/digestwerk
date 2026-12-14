# Einen Dienst auf OpenShift anschließen

Im Plattform-Checkout mit Bash und einem angemeldeten `oc` den Test-Namespace vorbereiten. Port und Pfad müssen zum HTTP-Dienst passen. Der Runner braucht Zugriff auf die Cluster-API.

```bash
REPO=owner/consumer
APP=api
NS=api-test
IMAGE="ghcr.io/${REPO,,}/$APP"
oc process --local -f openshift/app.yaml -p NAME="$APP" -p IMAGE="$IMAGE" \
  -p PORT=8080 -p READY_PATH=/ready | oc -n "$NS" apply -f -
oc process --local -f openshift/access.yaml -p NAME="$APP" | oc -n "$NS" apply -f -
```

Eine `ci.kubeconfig` mit Cluster-CA, Namespace und ServiceAccount `delivery-$APP` erstellen. Ein befristetes Token liefert `oc -n "$NS" create token "delivery-$APP"`. Vor Ablauf erneuern. Im Caller das Repository-Secret an `secrets.OPENSHIFT_KUBECONFIG` übergeben. Die Beispiele haben pro Dienst ein eigenes Secret.

```bash
base64 -w0 < ci.kubeconfig | gh secret set OPENSHIFT_KUBECONFIG --repo "$REPO"
gh variable set DIGESTWERK_REGISTRY_ONLY --body false --repo "$REPO"
gh workflow run service.yml --repo "$REPO"
```

Der ImageStream importiert `rolling` periodisch. Beim Release stößt der Publisher den Import sofort an. Der Deployment-Trigger übernimmt den Digest. Erst wenn die neue Generation vollständig bereit ist und die `imageID` der Pods passt, speichert der Publisher den gesunden Digest am Deployment.

```bash
oc -n "$NS" get istag "$APP:rolling" -o jsonpath='{.image.metadata.name}{"\n"}'
oc -n "$NS" get deployment "$APP" -o go-template='{{index .metadata.annotations "delivery.example.org/healthy"}}{{"\n"}}'
oc -n "$NS" get pods -l "app.kubernetes.io/instance=$APP" \
  -o custom-columns='POD:.metadata.name,READY:.status.containerStatuses[0].ready,IMAGEID:.status.containerStatuses[0].imageID'
```

Scheitert die Readiness, pausiert der Publisher den Trigger und setzt das Deployment im selben API-Aufruf auf `IMAGE@<letzter-gesunder-Digest>`. Er markiert den fehlerhaften Digest in GHCR mit `withdrawn-<Digesthex>`, stellt `rolling` wieder her, importiert und prüft erneut. Der Rückzugs-Tag sperrt spätere Versuche. Beim ersten Rollout ohne gesunden Vorgänger parkt der Publisher die Replikate bei null. Kandidaten- und Rückzugs-Tags für spätere Prüfungen aufbewahren. [OpenShift-ImageStream-Trigger](https://docs.redhat.com/en/documentation/openshift_container_platform/4.18/html/images/triggering-updates-on-imagestream-changes)
