/* A7CR sound-file writer. Writes exactly two fixed files under
 * /usr/share/avsystemsound/ (audio .bin + custom.txt CSV) with remount of
 * /usr (nflasha15 ext2, same as A7C2) to rw, verify, atomic publish, restore ro.
 * Self-contained: no probe.c dependency, no A7C2 model-index gate.
 *
 * Mode from request: 0=check only, 1=create/update.
 * Output: /tmp/jiritsu/shutter.files.result (A7SFILE1 ABI, 88 bytes)
 */
typedef unsigned long u64;typedef unsigned int u32;typedef long i64;typedef unsigned char u8;
#include "sound_files.private.h"
static i64 sc(i64 no,i64 a,i64 b,i64 c,i64 d,i64 e,i64 f){
    register i64 x0 __asm__("x0")=a,x1 __asm__("x1")=b,x2 __asm__("x2")=c;
    register i64 x3 __asm__("x3")=d,x4 __asm__("x4")=e,x5 __asm__("x5")=f,x8 __asm__("x8")=no;
    __asm__ volatile("svc 0":"+r"(x0):"r"(x1),"r"(x2),"r"(x3),"r"(x4),"r"(x5),"r"(x8):"memory","cc");return x0;
}
static i64 op(const char*p,i64 flags){return sc(56,-100,(i64)p,flags,0644,0,0);}
static i64 close_file(i64*fd){if(*fd<0)return 0;i64 v=sc(57,*fd,0,0,0,0,0);*fd=-1;return v;}
static u8 mounts[32768],scratch[65536];
static i64 read_all(const char*path,u8*out,u32 size){
    i64 fd=op(path,0);if(fd<0)return fd;u32 done=0,retry=0;
    while(done<size){i64 n=sc(63,fd,(i64)(out+done),size-done,0,0,0);
        if(n==-4&&retry++<3)continue;if(n<0){close_file(&fd);return n;}if(!n){close_file(&fd);return done;}
        if((u64)n>size-done){close_file(&fd);return -5;}done+=(u32)n;}
    close_file(&fd);return (i64)done;
}
static int write_all(i64 fd,const void*d,u32 n){u32 done=0,retry=0;
    while(done<n){i64 r=sc(64,fd,(i64)((const u8*)d+done),n-done,0,0,0);
        if(r==-4&&retry++<3)continue;if(r<=0||(u64)r>n-done)return -5;done+=(u32)r;}return 0;}
static int equal(const u8*a,const u8*b,u32 n){for(u32 i=0;i<n;i++)if(a[i]!=b[i])return 0;return 1;}

enum{SOUND_READ=0x88000,SOUND_CREATE=0x880c1,SOUND_DIRECTORY=0x8c000};
static const char*paths[2]={SOUND_AUDIO_PATH,"/usr/share/avsystemsound/custom.txt"};
struct FilesReport{u8 magic[8];u32 version,mode,phase,created;
    i64 status,rollback,remount,readonly,cleanup,euid,pid,model_status;};
static struct FilesReport out;
static u64 owned_dev[2],owned_ino[2];
_Static_assert(sizeof(struct FilesReport)==88,"Files ABI");

static i64 stat_file(i64 fd,u64*st){i64 v=sc(80,fd,(i64)st,0,0,0,0);if(v)return v;
    return (((u32*)st)[4]&0170000)==0100000?0:-22;}
static i64 mount_state(int ro){i64 n=read_all("/proc/mounts",mounts,sizeof(mounts));if(n<0)return n;
    const u8 prefix[]="/dev/nflasha15 /usr ext2 ";u32 size=sizeof(prefix)-1,matches=0;
    for(u32 i=0;i+size+3<=(u32)n;i++)if((!i||mounts[i-1]=='\n')&&equal(mounts+i,prefix,size)){
        if(mounts[i+size]!='r'||mounts[i+size+1]!=(ro?'o':'w')||mounts[i+size+2]!=',')return -30;matches++;}
    return matches==1?0:-22;}
static i64 remount(int ro){i64 v=sc(40,0,(i64)"/usr",0,0xc30UL+(ro?1:0),0,0);return v?v:mount_state(ro);}
static i64 sync_dir(void){i64 fd=op("/usr/share/avsystemsound",SOUND_DIRECTORY);if(fd<0)return fd;
    i64 v=sc(82,fd,0,0,0,0,0),c=close_file(&fd);return v?v:c;}

static i64 check(u32 index,int installed){
    i64 fd=op(paths[index],SOUND_READ);
    if(!installed){if(fd==-2)return 0;if(fd<0)return fd;close_file(&fd);return -17;}
    if(fd<0)return fd;
    u64 st[16];i64 v=stat_file(fd,st);
    if(!v&&st[6]!=sound_sizes[index])v=-84;
    u32 done=0;
    while(!v&&done<sound_sizes[index]){i64 n=sc(63,fd,(i64)(scratch+done),sound_sizes[index]-done,0,0,0);
        if(n<=0||(u64)n>sound_sizes[index]-done)v=n<0?n:-5;else done+=(u32)n;}
    if(!v&&!equal(scratch,sound_data[index],sound_sizes[index]))v=-84;
    i64 c=close_file(&fd);return v?v:c;}
static i64 remove_owned(u32 index){
    i64 fd=op(paths[index],SOUND_READ);if(fd<0)return fd;
    u64 st[16];i64 v=stat_file(fd,st);
    if(!v&&(st[0]!=owned_dev[index]||st[1]!=owned_ino[index]))v=-116;
    i64 c=close_file(&fd);if(!v)v=c;
    if(!v)v=sc(35,-100,(i64)paths[index],0,0,0,0);return v;}
static i64 create(u32 index){
    i64 fd=op(paths[index],SOUND_CREATE);if(fd<0)return fd;out.created|=1U<<index;
    u64 st[16];i64 v=stat_file(fd,st);
    if(!v){owned_dev[index]=st[0];owned_ino[index]=st[1];}
    if(!v)v=write_all(fd,sound_data[index],sound_sizes[index]);
    if(!v)v=sc(82,fd,0,0,0,0,0);
    i64 c=close_file(&fd);if(!v)v=c;
    if(!v)v=check(index,1);return v;}

__attribute__((visibility("default"))) void _init(void){
    const u8 tag[]="A7SFILE1";for(u32 i=0;i<8;i++)out.magic[i]=tag[i];
    out.version=1;out.euid=sc(175,0,0,0,0,0,0);out.pid=sc(172,0,0,0,0,0,0);
    out.status=0;
    u8 req[17];i64 n=-1;int rw=0;
    /* request: magic "A7CRFQ01" + u32 mode + u32 reserved */
    n=read_all("/tmp/jiritsu/a7cr.files.request",req,sizeof(req));
    if(n!=16||!equal(req,(const u8*)"A7CRFQ01",8)||*(u32*)(req+12)||*(u32*)(req+8)>2)out.status=-22;
    else out.mode=*(u32*)(req+8);
    if(!out.status){out.phase=1;out.status=mount_state(1);
        for(u32 i=0;i<2&&!out.status;i++)out.status=check(i,out.mode==2);}
    if(!out.status&&out.mode){
        out.phase=2;rw=1;out.remount=remount(0);out.status=out.remount;
        if(!out.status&&out.mode==1){
            for(u32 i=0;i<2&&!out.status;i++){out.phase=3+i;out.status=create(i);}
            if(!out.status)out.status=sync_dir();
            if(out.status){for(u32 j=2;j;j--)if(out.created&(1U<<(j-1))){
                i64 v=remove_owned(j-1);if(v&&!out.rollback)out.rollback=v;}
                i64 v=sync_dir();if(v&&!out.rollback)out.rollback=v;}
        } else if(!out.status){
            for(u32 j=2;j&&!out.status;j--){out.phase=5;out.status=check(j-1,1);
                if(!out.status)out.status=sc(35,-100,(i64)paths[j-1],0,0,0,0);}
            if(!out.status)out.status=sync_dir();
        }
    }
    if(rw)out.readonly=remount(1);else out.readonly=mount_state(1);
    if(out.readonly&&!out.status)out.status=out.readonly;
    if(!out.status)out.phase=9;
    out.cleanup=sc(35,-100,(i64)"/tmp/jiritsu/libJit.so",0,0,0,0);
    i64 fd=op("/tmp/jiritsu/shutter.files.result",0x241);
    if(fd>=0){write_all(fd,&out,sizeof(out));sc(82,fd,0,0,0,0,0);close_file(&fd);}
}
