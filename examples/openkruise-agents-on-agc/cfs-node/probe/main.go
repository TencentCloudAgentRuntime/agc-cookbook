package main

import (
	"context"
	"encoding/json"
	"fmt"
	"log"
	"net"
	"os"
	"regexp"
	"time"

	"github.com/container-storage-interface/spec/lib/go/csi"
	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials/insecure"
)

const socket = "unix:///node-csi/csi.sock"

type volume struct {
	Handle string

	Attributes map[string]string
	PodUID     string
	PodName    string
}

func main() {
	if len(os.Args) != 2 || (os.Args[1] != "publish" && os.Args[1] != "unpublish") {
		log.Fatal("expected publish or unpublish")
	}
	var v volume
	if err := json.NewDecoder(os.Stdin).Decode(&v); err != nil {
		log.Fatal(err)
	}
	uid := regexp.MustCompile("^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$")
	if v.Handle == "" || !regexp.MustCompile("^workspace-pool-[a-z0-9]+$").MatchString(v.PodName) || !uid.MatchString(v.PodUID) {
		log.Fatal("expected the provisioned test volume handle and the warm Pod UID")
	}
	target := "/var/lib/kubelet/pods/" + v.PodUID + "/volumes/kubernetes.io~empty-dir/cfs-host/workspace"
	conn, err := grpc.NewClient(socket, grpc.WithTransportCredentials(insecure.NewCredentials()))
	if err != nil {
		log.Fatal(err)
	}
	defer conn.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 55*time.Second)
	defer cancel()
	client := csi.NewNodeClient(conn)
	if os.Args[1] == "publish" {
		host, path := v.Attributes["host"], v.Attributes["path"]
		if net.ParseIP(host).To4() == nil || (path != "/agent-a" && path != "/agent-b") {
			log.Fatal("expected a CFS IPv4 address and an allowed directory")
		}
		v.Attributes = map[string]string{"host": host, "path": path, "vers": "4"}
		_, err = client.NodePublishVolume(ctx, &csi.NodePublishVolumeRequest{
			VolumeId: v.Handle, TargetPath: target, VolumeContext: v.Attributes,
			VolumeCapability: &csi.VolumeCapability{
				AccessType: &csi.VolumeCapability_Mount{
					Mount: &csi.VolumeCapability_MountVolume{FsType: "nfs"},
				},
				AccessMode: &csi.VolumeCapability_AccessMode{
					Mode: csi.VolumeCapability_AccessMode_MULTI_NODE_MULTI_WRITER,
				},
			},
		})
	} else {
		_, err = client.NodeUnpublishVolume(ctx, &csi.NodeUnpublishVolumeRequest{
			VolumeId: v.Handle, TargetPath: target,
		})
	}
	if err != nil {
		log.Fatal(err)
	}
	fmt.Printf("%s OK\n", os.Args[1])
}
