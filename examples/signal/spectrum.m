% 模拟教学代码，LabMate 只做静态读取
Fs = 500;
N = 20822;
t = (0:N-1) / Fs;
x = sin(2*pi*25*t);
plot(t(1:500), x(1:500));
Y = fft(x);
f = (0:N-1) * Fs / N;
