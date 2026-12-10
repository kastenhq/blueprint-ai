# Goal 

A blueprint to backup the mongoce database used by Maximo 

# How does it work 

We follow the IBM documentation for [backing up](https://www.ibm.com/docs/en/masv-and-l/cd?topic=suite-mongodb-maximo-application) and [restoring](https://www.ibm.com/docs/en/masv-and-l/cd?topic=suite-restoring-mongodb-maximo-application) the mongodb database. 

# Install and execute the blueprint 

## The image of the backup pod

The blueprint does not use its own MongoDB image. It reads the image of the `mongod` container
in the `mas-mongo-ce` StatefulSet, and runs the backup and restore pods with that same image.
The cluster can already pull this image, so there is no pull secret to create, and the tools
(`mongodump`, `mongorestore`, `mongosh`) are the version that matches the server.

Tested on MAS 9.1 (December 2026): the server is MongoDB 8.0.32, the image is `quay.io/ibmmas/mongo`, and it contains
`mongodump` and `mongorestore` 100.19.1 and `mongosh`. Check that your image has them too:

```
IMAGE=$(oc get statefulset mas-mongo-ce -n mongoce \
  -o jsonpath='{.spec.template.spec.containers[?(@.name=="mongod")].image}')
oc run mongo-tools-check -n mongoce --restart=Never --rm -i --image="$IMAGE" \
  --command -- sh -c 'which mongodump mongorestore mongosh'
```

If one of them is missing, replace `{{ .Phases.backupDiscovery.Output.image }}` and
`{{ .Phases.restoreDiscovery.Output.image }}` in the blueprint with an image that has them, for
example `docker.io/library/mongo` with the same major version as the server. Write the **full
name**, with the registry: on OpenShift 4.20, the short name `mongo` is an alias in
`/etc/containers/registries.conf.d/001-rhel-shortnames.conf` that points to another registry, and
the pull fails. Docker Hub can also refuse anonymous pulls; then link a pull secret to the
`default` service account of the `mongoce` namespace
(`oc secrets link default <secret> --for=pull -n mongoce`).

## Allow discovery of the `MAS_INSTANCE_ID`

we need to find a way to discover the MAS_INSTANCE_ID, always make sure you created the configmap mas-instance-id in the mongoce namespace

```
oc create configmap -n mongoce mas-instance-id --from-literal mas-instance-id=dev
```

You can use a comma separated list if you have multiple environment
```
oc create configmap -n mongoce mas-instance-id --from-literal mas-instance-id=dev,prod,uat
```

This allow granular restore per environment if needed. 

Then deploy the blueprint

```
oc create -f mongoce-blueprint.yaml 
```

- The `preBackupHook` must be applied before the backup acto

- The `postBackupHook` must be applied after the policy export onSuccess and onError 

![Setting up pre and post hook](./pre-post-actions-hook.png)


# Restoring 

For restoring we need to restore the mongoce-backup-pvc and recreate the mongoce-backup pod in the namespace mongoce. Once the pod is ready we trigger a mongorestore in a post restore hook: 

Configure the post restore hook including the post restore hook error.
![PostRestoreHook action](./postRestoreHook.png)

Then only restore the pvc by deselecting all artifacts but the backup PVC.
![Restore the mongoce-backup pvc and pod](./deselectAllArtifactsButBackupPVC.png)
