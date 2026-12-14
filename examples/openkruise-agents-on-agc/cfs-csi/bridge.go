// Single trusted demo tenant. One immutable publication per Cube.
// The helper's only mount destination is the fixed slot in the same Pod.
package main

import (
	"context"
	"fmt"
	"github.com/container-storage-interface/spec/lib/go/csi"
	"golang.org/x/sys/unix"
	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials/insecure"
	"log"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"time"
)

const slot = "/run/csi/mount-root/cfs/eab0d61a99b6696edb3d2aff87b585e8"
const backend = "/tmp/cfs-private.sock"
const published = "/run/oka-published"
const front = "@oka-cfs-claim"

func init() {
	if len(os.Args) == 2 && filepath.Base(os.Args[0]) == "bridge" {
		switch os.Args[1] {
		case "serve":
			serveCFS()
			os.Exit(0)
		case "attach", "detach":
			if err := transfer(os.Args[1]); err != nil {
				log.Fatal(err)
			}
			os.Exit(0)
		case "release":
			if err := release(); err != nil {
				log.Fatal(err)
			}
			os.Exit(0)
		}
	}
}

// Locate only the fixed workload entrypoint in the Pod PID namespace.
func transfer(op string) error {
	runtime.LockOSThread()
	paths, _ := filepath.Glob("/proc/[0-9]*/cmdline")
	var root string
	for _, p := range paths {
		cmd, _ := os.ReadFile(p)
		if string(cmd) == "tail\x00-f\x00/proc/self/stat\x00" {
			if root != "" {
				return fmt.Errorf("ambiguous workload")
			}
			root = filepath.Dir(p)
		}
	}
	if root == "" {
		return fmt.Errorf("workload entrypoint missing")
	}
	ns, err := unix.Open(root+"/ns/mnt", unix.O_RDONLY|unix.O_CLOEXEC, 0)
	if err != nil {
		return fmt.Errorf("pod mount namespace: %w", err)
	}
	defer unix.Close(ns)
	target := slot
	if op == "detach" {
		mounts, err := os.ReadFile(root + "/mountinfo")
		if err != nil {
			return err
		}
		if !strings.Contains(string(mounts), " "+slot+" ") {
			return nil
		}
		target = filepath.Dir(slot)
	}
	dst, err := unix.Open(root+"/root"+target, unix.O_PATH|unix.O_DIRECTORY|unix.O_NOFOLLOW, 0)
	if err != nil {
		return fmt.Errorf("fixed slot: %w", err)
	}
	defer unix.Close(dst)
	tree := -1
	if op == "attach" {
		tree, err = unix.OpenTree(unix.AT_FDCWD, published, unix.OPEN_TREE_CLONE|unix.OPEN_TREE_CLOEXEC)
		if err != nil {
			return fmt.Errorf("clone published NFS: %w", err)
		}
		defer unix.Close(tree)
	}
	if err = unix.Unshare(unix.CLONE_FS); err != nil {
		return fmt.Errorf("isolate mount worker fs: %w", err)
	}
	if err = unix.Setns(ns, unix.CLONE_NEWNS); err != nil {
		return fmt.Errorf("workload ns: %w", err)
	}
	if op == "attach" {
		if err = unix.MoveMount(tree, "", dst, "", unix.MOVE_MOUNT_F_EMPTY_PATH|unix.MOVE_MOUNT_T_EMPTY_PATH); err != nil {
			return fmt.Errorf("attach slot: %w", err)
		}
		return nil
	}
	return unix.Unmount(fmt.Sprintf("/proc/self/fd/%d/%s", dst, filepath.Base(slot)), unix.UMOUNT_NOFOLLOW)
}

type bridge struct {
	csi.UnimplementedNodeServer
	mu     sync.Mutex
	used   bool
	driver csi.NodeClient
}

func (b *bridge) NodePublishVolume(ctx context.Context, req *csi.NodePublishVolumeRequest) (*csi.NodePublishVolumeResponse, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	if b.used || req.TargetPath != slot || req.VolumeContext["csi.storage.k8s.io/pod.uid"] != os.Getenv("POD_UID") {
		return nil, fmt.Errorf("bad slot, pod, or repeated claim")
	}
	req.TargetPath = "/workspace"
	if err := (cfsProvider{}).Validate(req); err != nil {
		return nil, err
	}
	b.used = true
	// Do not relay caller-provided mount flags, secrets or staging paths.
	q := &csi.NodePublishVolumeRequest{VolumeId: os.Getenv("POD_UID"), TargetPath: published, Readonly: req.Readonly, VolumeCapability: &csi.VolumeCapability{AccessType: &csi.VolumeCapability_Mount{Mount: &csi.VolumeCapability_MountVolume{FsType: "nfs"}}, AccessMode: &csi.VolumeCapability_AccessMode{Mode: csi.VolumeCapability_AccessMode_MULTI_NODE_MULTI_WRITER}}, VolumeContext: map[string]string{"host": allowedHost, "path": req.VolumeContext["path"], "vers": "4", "options": "noresvport"}}
	_, err := b.driver.NodePublishVolume(ctx, q, grpc.WaitForReady(true))
	if err != nil {
		return nil, fmt.Errorf("official CFS NodePublish: %w", err)
	}
	if out, err := exec.Command("/tool/bridge", "attach").CombinedOutput(); err != nil {
		_, _ = b.driver.NodeUnpublishVolume(ctx, &csi.NodeUnpublishVolumeRequest{VolumeId: q.VolumeId, TargetPath: published})
		return nil, fmt.Errorf("guest attach: %v %s", err, out)
	}
	log.Printf("PUBLISHED %s %s", q.VolumeId, q.VolumeContext["path"])
	return &csi.NodePublishVolumeResponse{}, nil
}
func node() (*grpc.ClientConn, csi.NodeClient) {
	c, err := grpc.NewClient("unix://"+backend, grpc.WithTransportCredentials(insecure.NewCredentials()))
	if err != nil {
		log.Fatal(err)
	}
	return c, csi.NewNodeClient(c)
}
func release() error {
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	if out, err := exec.Command(os.Args[0], "detach").CombinedOutput(); err != nil {
		return fmt.Errorf("detach: %v %s", err, out)
	}
	c, n := node()
	defer c.Close()
	_, err := n.NodeUnpublishVolume(ctx, &csi.NodeUnpublishVolumeRequest{VolumeId: os.Getenv("POD_UID"), TargetPath: published})
	if err != nil {
		return err
	}
	mounts, err := os.ReadFile("/proc/self/mountinfo")
	if err != nil {
		return err
	}
	if strings.Contains(string(mounts), " "+published+" ") {
		return fmt.Errorf("publish mount remains")
	}
	fmt.Println("UNPUBLISHED")
	return nil
}
func serveCFS() {
	unix.Umask(0077)
	cmd := exec.Command("/csi-tencentcloud-cfs", "--nodeID="+os.Getenv("POD_UID"), "--endpoint=unix://"+backend, "--component_type=node")
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	if err := cmd.Start(); err != nil {
		log.Fatal(err)
	}
	go func() { log.Fatal("node driver exited: ", cmd.Wait()) }()
	c, n := node()
	defer c.Close()
	sock, err := net.Listen("unix", front)
	if err != nil {
		log.Fatal(err)
	}
	s := grpc.NewServer(grpc.MaxRecvMsgSize(65536))
	csi.RegisterNodeServer(s, &bridge{driver: n})
	log.Println("CFS bridge ready")
	log.Fatal(s.Serve(sock))
}
