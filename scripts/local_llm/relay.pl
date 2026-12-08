#!/usr/bin/perl
# Minimal TCP relay: listens on 0.0.0.0:$LISTEN_PORT inside a container and
# forwards every connection to $TARGET_HOST:$TARGET_PORT. Uses only modules
# shipped with Perl in the Ubuntu base image the benchmark tasks pin.
#
# Purpose: let a process in the WSL distro (Harbor, which runs the Terminus-2
# agent) reach a model server that only listens on the Windows loopback, by
# going through Docker Desktop's host.docker.internal. The container publishes
# the port on the WSL loopback only (see relay.sh); nothing else is exposed.
# It carries no credentials and adds no authentication: it must only ever
# point at a LOCAL model server.
use strict;
use warnings;
use IO::Select;
use POSIX ":sys_wait_h";

my $listen_port = $ENV{LISTEN_PORT} || 11435;
my $target_host = $ENV{TARGET_HOST} || "host.docker.internal";
my $target_port = $ENV{TARGET_PORT} || 11434;

my $sock_class = "IO::Socket::INET";
if (eval { require IO::Socket::IP; 1 }) { $sock_class = "IO::Socket::IP"; }
else { require IO::Socket::INET; }

my $server = $sock_class->new(
    LocalAddr => "0.0.0.0", LocalPort => $listen_port, Proto => "tcp",
    Listen => 64, ReuseAddr => 1,
) or die "listen failed: $@ $!\n";
$| = 1;
print "relay ($sock_class) listening on :$listen_port -> $target_host:$target_port\n";
$SIG{CHLD} = sub { 1 while waitpid(-1, WNOHANG) > 0 };
$SIG{TERM} = sub { exit 0 };

while (1) {
    my $client = $server->accept or next;
    my $pid = fork();
    if (!defined $pid) { close $client; next; }
    if ($pid) { close $client; next; }
    close $server;
    my $up = $sock_class->new(PeerHost => $target_host, PeerPort => $target_port,
                              Proto => "tcp", Timeout => 10)
        or do { print "upstream connect failed: $@ $!\n"; exit 1 };
    binmode($_) for ($client, $up);
    my $sel = IO::Select->new($client, $up);
    PUMP: while (my @ready = $sel->can_read) {
        for my $fh (@ready) {
            my $n = sysread($fh, my $buf, 65536);
            last PUMP unless $n;
            my $out = ($fh == $client) ? $up : $client;
            my $off = 0;
            while ($off < $n) {
                my $w = syswrite($out, $buf, $n - $off, $off);
                last PUMP unless defined $w;
                $off += $w;
            }
        }
    }
    exit 0;
}
