#!/bin/sh
# Print the digest of every base image and the tool versions inside every built image.
# usage: lock.sh "<base images>" "<built images>"
set -eu
for image in $1; do
    docker image inspect --format "$image {{index .RepoDigests 0}}" "$image"
done
for image in $2; do
    tc=$(docker run --rm --entrypoint tc "$image" -V)
    python=$(docker run --rm --entrypoint python3 "$image" --version)
    echo "$image $tc, $python"
done
