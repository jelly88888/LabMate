"""独立编写的静态片段及模拟记录。每科前 11 族训练、2 族开发、末 3 族盲测。"""

import json
from collections import Counter
from copy import deepcopy
from functools import lru_cache

from .curriculum import VARIANTS, make
from .data import DATA, sha

LESSONS = {
    "dsp": """窗函数端点¦w=hann(9); a=w(1);¦首点为零¦区分对称窗与周期窗
混叠折叠¦x=cos(2*pi*70*(0:99)/100);¦序列与30赫兹余弦相同¦核对采样频率和奈奎斯特范围
滑动平均启动¦y=filter(ones(1,3)/3,1,[3 6 9]);¦前三项为1、3、6¦注意因果滤波的初值
单边幅值标定¦A=2*abs(fft([1 0 -1 0]))/4;¦第二个频点幅值为1¦直流和末端点应单独处理
串口帧拼接¦u=double([1 2]); v=u(1)+256*u(2);¦解出513¦检查大小端与帧头错位
倒谱延迟定位¦c=real(ifft(log(abs(fft([1 0 .5 0])))));¦第二项接近零¦检查取对数前的零值保护
基线漂移拟合¦b=polyfit(0:3,[2 5 8 11],1);¦斜率为3¦保留拟合区间的单位
幅度包络¦z=hilbert([1 0 -1 0]); env=abs(z);¦包络各点接近1¦记录边缘效应
陷波零点¦num=[1 0 1]; H=polyval(num,1i);¦响应为零¦说明目标角频率
脉冲响应稳定性¦y=impz(1,[1 -.5],4);¦末样本为0.125¦检查极点模长
多通道重排¦m=reshape(1:6,2,[]);¦第二行是2、4、6¦检查交织通道的顺序
重叠分帧¦idx=1:2:7; frames=idx(:)+(0:3);¦共有4帧¦核对步长和帧尾
零相位滤波¦y=filtfilt([.5 .5],1,ones(1,30));¦中心样本为1¦区分离线双向与实时处理
频谱搬移¦z=fftshift([0 1 2 3]);¦首项为2¦核对偶数长度时的零频位置
双线性变换¦[b,a]=bilinear(1,[1 1],2);¦分母第二项为负0.6¦说明频率预畸变
周期图功率¦P=abs(fft(ones(1,8))).^2/8;¦首项为8¦区分功率和功率谱密度""",
    "mcu": """串口回显终止¦if(rx==13){line[len]=0;ready=1;}¦回车后出现就绪标志¦检查字符串尾部预留空间
计数器预分频¦uint32_t tick=72000000u/(psc+1u);¦预分频值71时为1兆赫兹¦区分寄存器值和实际除数
消抖采样历史¦hist=(hist<<1 | key)&7; stable=hist==7;¦连续三个高电平后置位¦不能用单张照片证明消抖
DMA 半传输¦if(flag&HT){consume(buf,capacity/2);}¦容量64时先取32项¦核对生产者覆盖时间
脉冲捕获回绕¦uint16_t dt=(uint16_t)(end-start);¦从65534到2计4个时钟¦先确认计数位宽
开漏总线读回¦release_sda(); ack=!read_sda();¦应答位低时标记为真¦区分释放与主动输出高电平
异步发送忙标志¦if(!busy){busy=1;start_tx(data);}¦忙时第二帧未启动¦检查完成回调是否清除忙标志
串口校验和¦for(i=0;i<n;i++) sum^=packet[i];¦初值0时字节3与5得到6¦注明帧头是否参与
矩阵键盘行列映射¦keycode=row*4+col;¦行2列1映射为9¦说明从零开始编号
中断临界区¦mask=save_irq(); snapshot=ticks; restore_irq(mask);¦退出后屏蔽位恢复¦检查嵌套调用
数模查表输出¦phase=(phase+step)%length; dac(table[phase]);¦长度8从7步进2后取下标1¦区分表长与输出周期
定时任务调度¦if(now-last>=interval){last+=interval;poll();}¦满足间隔后执行一次轮询¦检查阻塞造成的积压
位序交换¦uint16_t swapped=(word>>8)|(word<<8);¦输入0x1234得到0x3412¦明确无符号字长
低功耗唤醒源¦if(wake_status&RTC_ALARM){log_event();}¦闹钟事件被记录¦检查复位原因与唤醒原因
串口奇偶校验¦parity=0; while(v){parity^=1; v&=v-1;}¦输入7后标志为1¦核对奇校验与偶校验定义
电机换向保护¦disable_bridge(); wait_deadtime(); set_dir(dir);¦使能关闭后方向才改变¦核对事件日志先后关系""",
    "ds": """稳定插入排序¦while(j>0 && a[j-1].key>v.key){a[j]=a[j-1];--j;} a[j]=v;¦相同键保持输入次序¦注意比较条件是否包含等号
折半查找下界¦if(a[mid]<target) lo=mid+1; else hi=mid;¦在有重复项时返回最左位置¦明确右边界是否可取
循环队列判满¦int full=(rear+1)%cap==front;¦容量5时最多存4项¦说明空闲槽位
单链表逆置¦next=p->next; p->next=head; head=p; p=next;¦三个节点次序反转¦先保存原后继
成绩记录删除¦if(match){prev->next=cur->next; free(cur);}¦删除中间项后剩余两项相连¦检验头尾和空表
顺序栈溢出¦if(top==size-1) return 0; stack[++top]=value;¦满栈时拒绝入栈¦区分栈顶下标与元素个数
稀疏图入度¦for(e=head[u];e;e=e->next) indegree[e->to]++;¦两条入边累计为2¦说明有向图方向
二叉树叶子计数¦if(!node) return 0; if(!node->left&&!node->right) return 1;¦单节点返回1¦空树单独处理
哈希线性探测¦while(used[pos]) pos=(pos+1)%size;¦末槽冲突后回到首槽¦满表必须有终止条件
归并相等键¦out[k++]=a[i]<=b[j]?a[i++]:b[j++];¦相同键优先取左侧¦说明剩余区间处理
学生编号校验¦for(i=0;i<n;++i) if(strcmp(key,items[i].id)==0) return i;¦首项命中返回0¦区分未找到和首项命中
反向邻接表¦edge->next=rev[v]; rev[v]=edge;¦新入边位于链首¦核对逆图端点方向
模式串失配¦while(j && s[i]!=p[j]) j=prefix[j-1];¦失配后复用已有前缀¦避免回退文本游标
拓扑排序判环¦if(emitted!=vertices) return CYCLE;¦有向环导致输出数量不足¦必须处理多个零入度点
快速排序划分¦if(a[j]<pivot){swap(&a[i],&a[j]);i++;}¦小于枢轴的元素被移到左边¦检查相等元素和终止边界
最短路松弛¦if(d[u]!=INF && d[u]+w<d[v]) d[v]=d[u]+w;¦候选路径更短时更新¦区分不可达标记和数值溢出""",
}


@lru_cache(maxsize=1)
def corpus():
    visible, answers, oracle = {}, {}, {}
    for course, block in LESSONS.items():
        for i, line in enumerate(block.splitlines()):
            title, code, result, point = line.split("¦")
            family = f"lab64-{course}-{i:02}"
            split = "train" if i < 11 else "dev" if i < 13 else "test"
            for variant in VARIANTS:
                uid = family + "-" + variant
                row, sim, spec = make(course, title, code, result, point, variant)
                row["task"] = f"复核《{title}》。" + row["task"]
                if variant == "two_part":
                    row["task"] += "按题列出代码、运行证据和缺项，不改动原件。"
                if variant == "history":
                    row["task"] += "只反馈本次核查意见，保持旧报告不变。"
                if variant == "exercise":
                    row["task"] += "核对题目和回答的对应关系，只在对话中说明。"
                visible[uid], answers[uid] = row, sim
                oracle[uid] = dict(**spec, family=family, split=split)
    manifest = dict(
        version="lab64.1",
        counts=dict(Counter(x["split"] for x in oracle.values())),
        ids=sorted(visible),
        checksum=sha([visible, answers, oracle]),
    )
    return dict(visible=visible, responses=answers, oracle=oracle, manifest=manifest)


def item(name, uid):
    data = corpus()[name]
    return deepcopy(data if name == "manifest" else data[uid])


def check_bank():
    manifest = corpus()["manifest"]
    if json.loads((DATA / "courses64.json").read_text("utf8")) != manifest:
        raise ValueError("题库校验失败")
    return manifest
