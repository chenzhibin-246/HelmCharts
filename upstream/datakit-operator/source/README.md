# DataKit Operator Helm Chart

## Requirements

Use Helm 3 and a cluster that supports `admissionregistration.k8s.io/v1`. See the [Kubernetes requirements](https://docs.guance.com/datakit/datakit-operator/#prerequisites).

## Installing

```shell
helm install datakit-operator datakit-operator --repo https://pubrepo.guance.com/chartrepo/datakit-operator -n datakit --create-namespace
```

For existing installations, follow the [Helm upgrade instructions](https://docs.guance.com/datakit/datakit-operator/#install).

## Uninstalling

```shell
helm uninstall datakit-operator -n datakit
```

## Tracing injection

The chart includes a Java Beacon rule for Pods with the `admission.datakit/beacon-java-lib.version` version annotation in the `default` namespace. See the guides for [Beacon](https://docs.guance.com/datakit/operator-beacon/), [OpenTelemetry](https://docs.guance.com/datakit/operator-otel/), and [DDTrace](https://docs.guance.com/datakit/operator-ddtrace/).

## Logs and profiles

Use [logfwd](https://docs.guance.com/datakit/operator-logfwd/) to forward log files through a sidecar or [logging configuration injection](https://docs.guance.com/datakit/operator-logging/) for direct collection by DataKit on the node. Use [Flameshot](https://docs.guance.com/datakit/operator-flameshot/) to profile processes on a schedule or at CPU or memory thresholds.

## Central election

The chart includes Kubernetes Lease permissions. See [central election setup](https://docs.guance.com/datakit/datakit-operator/#central-election).

## Configuration

Set injection rules in `configmap.jsonconfig`. Use the following command to view the chart defaults.

```shell
helm show values datakit-operator --repo https://pubrepo.guance.com/chartrepo/datakit-operator
```

DDTrace is an open-source tracing project started by Datadog. Datadog and the other contributors hold the copyright. DataKit Operator supports DDTrace data ingestion. Use of DDTrace is subject to the applicable open-source license.
