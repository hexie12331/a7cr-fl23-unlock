/* A7CR targeted sound-registry probe: read candidate offsets directly.
 * Tries several base+offset candidates, scores each for the 25x176 table
 * signature. READ-ONLY. Output: /tmp/jiritsu/shutter.scan.result
 */
typedef unsigned long u64;typedef unsigned int u32;typedef long i64;typedef unsigned char u8;
static i64 sc(i64 no,i64 a,i64 b,i64 c,i64 d,i64 e,i64 f){
    register i64 x0 __asm__("x0")=a,x1 __asm__("x1")=b,x2 __asm__("x2")=c;
    register i64 x3 __asm__("x3")=d,x4 __asm__("x4")=e,x5 __asm__("x5")=f,x8 __asm__("x8")=no;
    __asm__ volatile("svc 0":"+r"(x0):"r"(x1),"r"(x2),"r"(x3),"r"(x4),"r"(x5),"r"(x8):"memory","cc");return x0;
}
static i64 op(const char*p,i64 flags){return sc(56,-100,(i64)p,flags,0644,0,0);}
static void cl(i64 fd){if(fd>=0)sc(57,fd,0,0,0,0,0);}
static u8 maps[524288];
static i64 read_all(const char*path,u8*out,u32 size){
    i64 fd=op(path,0);if(fd<0)return fd;u32 done=0,retries=0;
    while(done<size){i64 n=sc(63,fd,(i64)(out+done),size-done,0,0,0);
        if(n==-4&&retries++<3)continue;if(n<0){cl(fd);return n;}if(!n){cl(fd);return done;}
        if((u64)n>size-done){cl(fd);return -5;}done+=(u32)n;}
    cl(fd);return -75;
}
static int write_all(i64 fd,const void*data,u32 size){
    u32 done=0,retries=0;while(done<size){i64 n=sc(64,fd,(i64)((const u8*)data+done),size-done,0,0,0);
        if(n==-4&&retries++<3)continue;if(n<=0||(u64)n>size-done)return -5;done+=(u32)n;}return 0;
}
static int hex(const u8*b,u32 end,u32*at,u64*v){u32 begin=*at;*v=0;
    while(*at<end){u8 c=b[*at];u32 x;if(c>='0'&&c<='9')x=c-'0';else if(c>='a'&&c<='f')x=c-'a'+10;else break;
        if(*at-begin>=16)return 0;*v=(*v<<4)|x;(*at)++;}return *at>begin;}

struct Report{
    u8 magic[8];u32 version,index;i64 status;u64 base;
    u32 tried;u64 best_addr;u32 best_score;u32 cand_score[8];u64 cand_addr[8];
    u8 entries[25][176];u8 image_mode[16];
};
static struct Report out;
_Static_assert(sizeof(struct Report)==4568,"Probe ABI");
static i64 memget(i64 fd,u64 at,void*o,u32 n){i64 r=sc(67,fd,(i64)o,n,at,0,0);return r==(i64)n?0:(r<0?r:-5);}
static u32 score(const u8*b){u32 seen=0,n=0;
    for(u32 i=0;i<25;i++){u8 k=b[i*176+1];if(k>=1&&k<=25){u32 bit=1u<<(k-1);if(!(seen&bit)){seen|=bit;n++;}}}
    return n;}
static u64 find_base(i64 len){u32 begin=0;u64 base=0;u32 count=0;
    for(u32 i=0;i<len;i++)if(maps[i]=='\n'){
        u32 at=begin;u64 s,e,o;
        if(hex(maps,i,&at,&s)&&at<i&&maps[at++]=='-'&&hex(maps,i,&at,&e)){
            while(at<i&&maps[at]!=' ')at++;while(at<i&&maps[at]==' ')at++;
            while(at<i&&maps[at]!=' ')at++;while(at<i&&maps[at]==' ')at++;
            if(hex(maps,i,&at,&o)&&o==0){
                const u8 suf[]="/appFw.so";u32 l=i-begin;
                if(l>=sizeof(suf)-1){int m=1;for(u32 j=0;j<sizeof(suf)-1;j++)if(maps[i-(sizeof(suf)-1)+j]!=suf[j]){m=0;break;}
                    if(m){base=s;count++;}}
            }
        }
        begin=i+1;
    }
    return count==1?base:0;}

__attribute__((visibility("default"))) void _init(void){
    const u8 tag[]="A7PRB001";for(u32 i=0;i<8;i++)out.magic[i]=tag[i];
    out.version=1;out.status=0;
    i64 n=read_all("/proc/self/maps",maps,sizeof(maps));
    if(n<0){out.status=n;}
    else{
        u64 base=find_base((u32)n);
        if(!base)out.status=-2;
        else{
            out.base=base;
            i64 fd=op("/proc/self/mem",0);
            if(fd<0)out.status=fd;
            else{
                /* A7C2 registry offset 0x7ed2098. A7CR appFw.so is larger;
                 * try a range of candidate offsets around known data region. */
                u64 cands[8]={0x7ed2098UL,0x7ec2098UL,0x7ee2098UL,0x6ed2098UL,
                              0x5ed2098UL,0x4ed2098UL,0x3ed2098UL,0x2ed2098UL};
                u8 buf[25*176];
                for(u32 c=0;c<8;c++){
                    u64 at=base+cands[c];
                    out.cand_addr[c]=at;
                    if(!memget(fd,at,buf,sizeof(buf))){
                        u32 s=score(buf);out.cand_score[c]=s;
                        if(s>out.best_score){out.best_score=s;out.best_addr=at;}
                    }else out.cand_score[c]=0xffffffff;
                    out.tried++;
                }
                if(out.best_score>=20)memget(fd,out.best_addr,out.entries,sizeof(out.entries));
                else out.status=-60;
                cl(fd);
            }
        }
    }
    n=read_all("/sys/power/image_mode",out.image_mode,sizeof(out.image_mode));
    if(n<0&&!out.status)out.status=n;
    i64 fd=op("/tmp/jiritsu/shutter.scan.result",0x241);
    if(fd>=0){write_all(fd,&out,sizeof(out));sc(82,fd,0,0,0,0,0);cl(fd);}
}
