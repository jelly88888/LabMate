import {expect,it} from 'vitest'
import {jobNumber} from './api'
it('补全实验编号',()=>{expect(jobNumber('6')).toBe('06');expect(jobNumber('010')).toBe('10')})
it('拒绝空值和路径',()=>{expect(jobNumber('')).toBe('');expect(jobNumber('../1')).toBe('')})
