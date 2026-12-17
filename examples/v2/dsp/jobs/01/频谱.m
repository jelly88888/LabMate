% 模拟教学代码
fs = 500;
N = 20822;
xd = sin(2*pi*30*(0:N-1)/fs);
plot(xd(1:500));
Y = fft(xd);
