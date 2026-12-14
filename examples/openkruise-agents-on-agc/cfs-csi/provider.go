// CFS provider for OpenKruise Agents v0.6.0 storage-cli. This lab only
// permits a dedicated export and two preprovisioned directories.
package main

import (
	"context"
	"fmt"
	"github.com/container-storage-interface/spec/lib/go/csi"
	"github.com/openkruise/agents/pkg/agent-runtime/storage-cli/storage"
	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials/insecure"
	"net"
	"os"
	"strings"
	"time"
)

var allowedHost string

type cfsProvider struct{}

func init()                        { storage.Register(cfsProvider{}) }
func (cfsProvider) Driver() string { return "com.tencent.cloud.csi.cfs" }
func (cfsProvider) SubDir() string { return "cfs" }
func (cfsProvider) Validate(q *csi.NodePublishVolumeRequest) error {
	v := q.VolumeContext
	if q.TargetPath != "/workspace" || allowedHost == "" || v["host"] != allowedHost || (v["path"] != "/agent-a" && v["path"] != "/agent-b") || v["vers"] != "4" || v["options"] != "" || v["fsid"] != "" || len(q.GetVolumeCapability().GetMount().GetMountFlags()) != 0 || len(q.Secrets) != 0 || !strings.HasPrefix(q.VolumeId, "pv-cfs-workspace-") {
		return fmt.Errorf("CFS request outside demo allowed set")
	}
	for k := range v {
		switch k {
		case "host", "path", "vers", "csi.storage.k8s.io/pod.uid":
		default:
			return fmt.Errorf("unknown attribute %q", k)
		}
	}
	return nil
}
func (p cfsProvider) Mount(ctx context.Context, q *csi.NodePublishVolumeRequest, debug bool) error {
	if q.TargetPath != slot {
		return fmt.Errorf("wrong slot")
	}
	if err := os.MkdirAll(slot, 0755); err != nil {
		return err
	}
	ctx, cancel := context.WithTimeout(ctx, 20*time.Second)
	defer cancel()
	c, err := grpc.NewClient("passthrough:///cfs", grpc.WithTransportCredentials(insecure.NewCredentials()), grpc.WithContextDialer(func(ctx context.Context, _ string) (net.Conn, error) {
		return (&net.Dialer{}).DialContext(ctx, "unix", front)
	}))
	if err != nil {
		return err
	}
	defer c.Close()
	if _, err := csi.NewNodeClient(c).NodePublishVolume(ctx, q, grpc.WaitForReady(true)); err != nil {
		return err
	}
	for n := 0; n < 30; n++ {
		b, err := os.ReadFile(q.TargetPath + "/.workspace-id")
		if err == nil && strings.TrimSpace(string(b)) == strings.TrimPrefix(q.VolumeContext["path"], "/") {
			return nil
		}
		time.Sleep(100 * time.Millisecond)
	}
	return fmt.Errorf("CFS marker absent or wrong in guest after NodePublish")
}
func (cfsProvider) Unmount(context.Context, *csi.NodePublishVolumeRequest) error {
	return fmt.Errorf("use dedicated release helper")
}
